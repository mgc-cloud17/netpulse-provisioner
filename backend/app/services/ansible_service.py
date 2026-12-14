"""Async wrapper around ansible-runner for idempotent edge-node playbooks."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from app.core.config import Settings, get_settings

try:
    import ansible_runner  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - Windows host without POSIX pty
    ansible_runner = None  # type: ignore[assignment]

logger = logging.getLogger("netpulse.ansible")

OperationType = Literal["provision", "deprovision"]


@dataclass(frozen=True, slots=True)
class AnsibleExecutionResult:
    """Normalized execution output persisted to execution_logs."""

    operation_type: OperationType
    playbook_name: str
    runner_status: str
    return_code: int | None
    stdout: str
    stderr: str
    started_at: datetime
    finished_at: datetime
    duration_seconds: Decimal

    @property
    def succeeded(self) -> bool:
        """Return True only when Ansible converged with return code 0."""
        return self.return_code == 0 and self.runner_status == "successful"


class AnsibleService:
    """Executes Ansible playbooks in background threads with strict timeouts."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def _resolve_ansible_dir(self) -> Path:
        container_dir = Path("/app/ansible")
        if container_dir.is_dir():
            return container_dir
        repo_root = Path(__file__).resolve().parents[3]
        return repo_root / "ansible"

    def _invoke_runner(
        self,
        playbook_name: str,
        extravars: dict[str, Any],
    ) -> tuple[str, int | None, str, str]:
        if ansible_runner is None:
            raise RuntimeError("ansible-runner package is not available in this runtime")

        ansible_dir = self._resolve_ansible_dir()
        playbook_path = ansible_dir / "playbooks" / playbook_name
        inventory_path = ansible_dir / "inventory" / "hosts.yml"
        cfg_path = ansible_dir / "ansible.cfg"

        with tempfile.TemporaryDirectory(prefix="netpulse-runner-") as tmp_dir:
            runner = ansible_runner.run(
                private_data_dir=tmp_dir,
                playbook=str(playbook_path),
                inventory=str(inventory_path),
                extravars=extravars,
                envvars={
                    "ANSIBLE_CONFIG": str(cfg_path),
                    "ANSIBLE_PRIVATE_KEY_FILE": self._settings.ansible_ssh_key_path,
                    "ANSIBLE_HOST_KEY_CHECKING": "False",
                },
                quiet=True,
            )
            stdout_text = _read_stream(getattr(runner, "stdout", None))
            stderr_text = _read_stream(getattr(runner, "stderr", None))
            status_str = str(getattr(runner, "status", "failed") or "failed")
            rc = getattr(runner, "rc", None)
            return status_str, rc, stdout_text, stderr_text

    async def run_playbook(
        self,
        operation_type: OperationType,
        playbook_name: str,
        extravars: dict[str, Any],
        *,
        timeout_seconds: int | None = None,
    ) -> AnsibleExecutionResult:
        """Run a playbook off the event loop with timeout enforcement."""
        effective_timeout = timeout_seconds or self._settings.ansible_timeout_seconds
        started_at = datetime.now(UTC)

        try:
            async with asyncio.timeout(effective_timeout):
                runner_status, rc, stdout_text, stderr_text = await asyncio.to_thread(
                    self._invoke_runner,
                    playbook_name,
                    extravars,
                )
        except TimeoutError:
            finished_at = datetime.now(UTC)
            duration = _quantize_duration(started_at, finished_at)
            msg = f"Ansible playbook '{playbook_name}' timed out after {effective_timeout}s"
            logger.error(
                "ansible_playbook_timeout",
                extra={"playbook": playbook_name, "timeout_seconds": effective_timeout},
            )
            return AnsibleExecutionResult(
                operation_type=operation_type,
                playbook_name=playbook_name,
                runner_status="timeout",
                return_code=None,
                stdout="",
                stderr=msg,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration,
            )
        except Exception as exc:
            finished_at = datetime.now(UTC)
            duration = _quantize_duration(started_at, finished_at)
            logger.exception(
                "ansible_playbook_exception",
                extra={"playbook": playbook_name, "error": str(exc)},
            )
            return AnsibleExecutionResult(
                operation_type=operation_type,
                playbook_name=playbook_name,
                runner_status="failed",
                return_code=-1,
                stdout="",
                stderr=str(exc),
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=duration,
            )

        finished_at = datetime.now(UTC)
        duration = _quantize_duration(started_at, finished_at)
        return AnsibleExecutionResult(
            operation_type=operation_type,
            playbook_name=playbook_name,
            runner_status=runner_status,
            return_code=rc,
            stdout=stdout_text,
            stderr=stderr_text,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=duration,
        )

    async def run_provision_vlan(
        self,
        *,
        request_id: str,
        vlan_id: int,
        ip_prefix: str,
        gateway_ip: str,
        prefix_length: int,
        tenant: str,
        environment: str,
        parent_interface: str = "eth0",
    ) -> AnsibleExecutionResult:
        """Execute provision_vlan.yml against target-edge-node."""
        return await self.run_playbook(
            "provision",
            "provision_vlan.yml",
            {
                "request_id": request_id,
                "vlan_id": vlan_id,
                "ip_prefix": ip_prefix,
                "gateway_ip": gateway_ip,
                "prefix_length": prefix_length,
                "parent_interface": parent_interface,
                "tenant": tenant,
                "environment": environment,
            },
        )

    async def run_deprovision_vlan(
        self,
        *,
        request_id: str,
        vlan_id: int,
        ip_prefix: str,
        gateway_ip: str,
        parent_interface: str = "eth0",
    ) -> AnsibleExecutionResult:
        """Execute deprovision_vlan.yml against target-edge-node."""
        return await self.run_playbook(
            "deprovision",
            "deprovision_vlan.yml",
            {
                "request_id": request_id,
                "vlan_id": vlan_id,
                "ip_prefix": ip_prefix,
                "gateway_ip": gateway_ip,
                "parent_interface": parent_interface,
            },
        )


def _read_stream(stream: Any) -> str:
    if stream is None:
        return ""
    if isinstance(stream, str):
        return stream
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    read_fn = getattr(stream, "read", None)
    if callable(read_fn):
        content = read_fn()
        if isinstance(content, bytes):
            return content.decode("utf-8", errors="replace")
        return str(content or "")
    return str(stream)


def _quantize_duration(started_at: datetime, finished_at: datetime) -> Decimal:
    seconds = max((finished_at - started_at).total_seconds(), 0.0)
    return Decimal(f"{seconds:.3f}")
