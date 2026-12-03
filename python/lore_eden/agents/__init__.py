"""Driving a CLI coding agent, and answering what it asks for.

Deliberately separate pieces:

- :mod:`~lore_eden.agents.protocol` — the stream-json wire format. Pure
  functions over dicts; no process, no policy, no I/O.
- :mod:`~lore_eden.agents.policy` — what a host decides when a tool asks
  permission.
- :mod:`~lore_eden.agents.bridge` — the loop that joins them, over a turn
  handle :mod:`lore_eden.execution` hands it. Where the turn runs is that
  package's business, and nothing here names it.
- :mod:`~lore_eden.agents.invocation` — building the command line, and the
  undocumented flag couplings that make one work.
- :mod:`~lore_eden.agents.prompts` — the seam where a host says what to do.
- :mod:`~lore_eden.agents.launch` and the top-level :mod:`lore_eden.environment`
  leaf it reads a policy from — what a launch is allowed to be.

The version this came from had all of it in one 1,400-line class, interleaved
with one control plane's scope-rerouting, rework budgets, rate limits and
telemetry. The protocol is the same everywhere; the policy never is.
"""

from lore_eden.agents.bridge import BridgeOutcome, PermissionBridge
from lore_eden.agents.invocation import (
    DEFAULT_BINARIES,
    CliAdapter,
    CliInvocation,
    InvocationRequest,
    OutputFormat,
    UnsupportedInvocationError,
    apply_cursor_effort,
    build_invocation,
    claude_oauth_env,
    environment_for,
    resolve_binary,
)
from lore_eden.agents.launch import (
    LaunchContext,
    LaunchPolicy,
    LaunchPolicySource,
    PreflightFailed,
    resolve_policy,
)
from lore_eden.agents.policy import (
    PermissionDecision,
    PermissionPolicy,
    PermissionRequest,
    allow_all,
    deny_all,
)
from lore_eden.agents.prompts import (
    PromptBuilder,
    PromptContext,
    StaticPrompt,
    TemplatePrompt,
    write_prompt_file,
)
from lore_eden.agents.protocol import (
    build_control_response,
    build_user_message,
    extract_permission_request,
    parse_stream_line,
    result_payload_status,
)
from lore_eden.environment import (
    CredentialMode,
    EnvironmentPolicy,
    SanitizedEnvironment,
    credential_mode_from_environment,
    sanitize_environment,
)

__all__ = [
    "BridgeOutcome",
    "CredentialMode",
    "EnvironmentPolicy",
    "LaunchContext",
    "LaunchPolicy",
    "LaunchPolicySource",
    "PreflightFailed",
    "SanitizedEnvironment",
    "credential_mode_from_environment",
    "resolve_policy",
    "sanitize_environment",
    "CliAdapter",
    "CliInvocation",
    "DEFAULT_BINARIES",
    "InvocationRequest",
    "OutputFormat",
    "PromptBuilder",
    "PromptContext",
    "StaticPrompt",
    "TemplatePrompt",
    "UnsupportedInvocationError",
    "apply_cursor_effort",
    "build_invocation",
    "claude_oauth_env",
    "environment_for",
    "resolve_binary",
    "write_prompt_file",
    "PermissionBridge",
    "PermissionDecision",
    "PermissionPolicy",
    "PermissionRequest",
    "allow_all",
    "build_control_response",
    "build_user_message",
    "deny_all",
    "extract_permission_request",
    "parse_stream_line",
    "result_payload_status",
]
