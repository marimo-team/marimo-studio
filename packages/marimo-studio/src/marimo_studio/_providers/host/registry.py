"""Build and cache the installed-provider registry.

The registry derives each durable key from distribution and entry-point
identity, rejects conflicts, and scans independent candidates concurrently.
Import, metadata, availability, and starter failures remain attached to their
registration so healthy providers stay available and provider diagnostics can
explain how to recover.

Built-in providers run in process. Third-party calls use owned worker processes.
Both return through the same conformance checks. Discovery, provider identity,
installed version, and starters are cached, while availability is checked when
an operation needs it.
"""

from __future__ import annotations

import math
from collections.abc import Generator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from contextlib import contextmanager, suppress
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass, replace
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from threading import Lock, RLock
from typing import TypeVar, cast

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from marimo_studio._processes.cancellation import current_provider_cancellation
from marimo_studio._processes.operation import ProviderCommandError
from marimo_studio._processes.supervisor import (
    find_process_cleanup_error,
    raise_process_cleanup,
)
from marimo_studio._processes.tools import current_tools
from marimo_studio._providers.host.conformance import (
    ProviderConformance,
    provider_methods,
)
from marimo_studio._providers.host.identity import (
    BUILTIN_PROVIDER_DISTRIBUTION,
    BUILTIN_PROVIDER_REQUIREMENTS,
    ProviderProvenance,
    provider_key,
    starter_id,
)
from marimo_studio._providers.host.installation import (
    install_action,
    requirement_installed,
)
from marimo_studio._providers.host.operations.process import (
    DEFAULT_PROVIDER_EXTENSION_TIMEOUT,
    ProviderOperationCancelled,
    ProviderOperationError,
    ProviderProcessSpec,
    availability_in_provider_process,
    build_in_provider_process,
    create_in_provider_process,
    describe_in_provider_process,
    inspect_in_provider_process,
    render_in_provider_process,
    starters_in_provider_process,
)
from marimo_studio._providers.host.starters import (
    validate_starter_context,
    validate_starter_plan,
    validate_starters,
)
from marimo_studio._providers.host.working_tree import (
    source_digest,
    working_tree_source,
)
from marimo_studio.errors import (
    ConfigurationError,
    MarimoStudioError,
    ProviderNotFoundError,
    ViewProjectError,
)
from marimo_studio.view_providers import (
    BuildProfile,
    BuildRequest,
    BuildResult,
    InspectionRequest,
    ProjectDiagnostic,
    ProjectInspection,
    ProviderAvailability,
    ProviderCancellation,
    ProviderInfo,
    ProviderStarter,
    RenderProvider,
    RenderRequest,
    RenderResult,
    StarterContext,
    StarterPlan,
    ViewProject,
    ViewProvider,
)

ENTRY_POINT_GROUP = "marimo_studio.view_provider"
# Option validation keeps the record type, so a catalog project stays one.
_Project = TypeVar("_Project", bound=ViewProject)
_DISCOVERY_WORKERS = 8
_STARTER_WORKERS = 8


@dataclass(frozen=True)
class ProviderCandidate:
    """Identify one installed entry point before its provider is loaded."""

    registration: str
    distribution: str
    version: str
    entry_point: EntryPoint
    source: tuple[Path, ...] = ()

    @property
    def key(self) -> str:
        return provider_key(self.distribution, self.registration)


@dataclass(frozen=True)
class ProviderDiagnostic:
    """Final diagnostic state for one installed provider registration."""

    registration: str
    distribution: str
    version: str
    provider_key: str | None
    error: str | None
    info: ProviderInfo | None
    availability: ProviderAvailability | None
    starters: tuple[str, ...]

    @property
    def loaded(self) -> bool:
        return self.info is not None and self.error is None

    def to_dict(self) -> dict[str, object]:
        value: dict[str, object] = {
            "key": self.provider_key,
            "registration": self.registration,
            "distribution": self.distribution,
            "version": self.version,
            "loaded": self.loaded,
            "error": self.error,
            "availability": (
                self.availability.to_dict() if self.availability is not None else None
            ),
            "starters": list(self.starters),
        }
        if self.info is not None:
            value.update(self.info.to_dict())
        return value


class _RegisteredProvider:
    """Expose one provider after validation and error isolation."""

    def __init__(
        self,
        provider: ViewProvider | None,
        candidate: ProviderCandidate,
        registry: ProviderRegistry,
        requirement: str,
        process: ProviderProcessSpec | None,
        info: object,
        extension_timeout: float,
        *,
        can_render: bool,
    ) -> None:
        self.key = candidate.key
        self.can_render = can_render
        self.distribution = canonicalize_name(candidate.distribution)
        self.version = candidate.version
        self.registration = candidate.registration
        self.requirement = requirement
        # Each isolated operation imports the provider's current files. An
        # in-process provider runs the code this process imported.
        self.source = candidate.source if process is not None else ()
        self._provider = provider
        self._registry = registry
        self._process = process
        self._extension_timeout = extension_timeout
        self._starter_lock = Lock()
        self._starters: tuple[ProviderStarter, ...] | None = None
        # Tool versions differ between notebooks whose pixi environments
        # provide their own tools, so availability is kept per environment.
        self._availability: dict[str, ProviderAvailability] = {}
        self._conformance = ProviderConformance(
            self.key,
            info,
            distribution=self.distribution,
            version=self.version,
        )
        self.info = self._conformance.info

    @staticmethod
    def _cancellation() -> ProviderCancellation:
        return current_provider_cancellation() or ProviderCancellation()

    @contextmanager
    def _guard(self, action: str, source: Path | None = None) -> Generator[None]:
        """Report an unexpected provider failure as a Studio error for ``action``."""
        try:
            yield
        except MarimoStudioError as failure:
            raise_process_cleanup(failure)
            raise
        except Exception as failure:
            raise_process_cleanup(failure)
            # A command budget or limit explains itself. Other failures are
            # provider bugs, so their type helps the provider's author.
            detail = (
                str(failure)
                if isinstance(failure, (ProviderCommandError, ProviderOperationError))
                else f"{type(failure).__name__}: {failure}"
            )
            raise ViewProjectError(
                f"View provider {self.key!r} could not {action}: {detail}",
                source=source,
            ) from failure

    def availability(self) -> ProviderAvailability:
        cancellation = self._cancellation()
        try:
            availability = self._conformance.validate_availability(
                availability_in_provider_process(
                    self._process,
                    cancellation,
                    self._extension_timeout,
                )
                if self._process is not None
                else self._local_provider().availability()
            )
            self._registry._clear_error(self.key, "availability")
        except Exception as error:
            raise_process_cleanup(error)
            # A cancelled check says nothing about the provider. The version a
            # build already read stays in its provenance.
            if cancellation.cancelled:
                raise
            self._registry._record_error(self.key, "availability", error)
            availability = ProviderAvailability(
                available=False,
                reason=f"{type(error).__name__}: {error}",
                action="Repair or remove the provider registration.",
            )
        tools = current_tools()
        if not availability.available and tools.problem is not None:
            # The pixi failure may be unrelated to this provider's requirement,
            # so it adds context and keeps the provider's own recovery action.
            detail = f"The notebook's pixi environment is unavailable: {tools.problem}"
            availability = replace(
                availability,
                reason=(
                    f"{availability.reason} {detail}" if availability.reason else detail
                ),
                action=availability.action
                or "Fix the error in the notebook's pixi metadata.",
            )
        if not availability.available and not _installed(self.requirement):
            # The provider names what it lacks. The host knows how Studio
            # started, so it gives the command that adds the requirement.
            availability = replace(
                availability, action=install_action(self.requirement)
            )
        self._availability[tools.identity] = availability
        return availability

    def starters(self) -> tuple[ProviderStarter, ...]:
        with self._starter_lock:
            if self._starters is not None:
                return self._starters
            cancellation = self._cancellation()
            try:
                starters = validate_starters(
                    self.key,
                    starters_in_provider_process(
                        self._process,
                        cancellation,
                        self._extension_timeout,
                    )
                    if self._process is not None
                    else self._local_provider().starters(),
                )
                self._registry._clear_error(self.key, "starters")
                self._starters = starters
                return starters
            except Exception as error:
                raise_process_cleanup(error)
                if cancellation.cancelled:
                    raise
                self._registry._record_error(self.key, "starters", error)
                return ()

    def create(
        self,
        starter: ProviderStarter,
        context: StarterContext,
    ) -> StarterPlan:
        validate_starters(self.key, (starter,))
        context = validate_starter_context(self.key, context, starter)
        with self._guard(f"create starter {starter.key!r}"):
            plan = (
                create_in_provider_process(
                    self._process,
                    starter,
                    context,
                    self._cancellation(),
                    self._extension_timeout,
                )
                if self._process is not None
                else self._local_provider().create(starter, context)
            )
        return validate_starter_plan(self.key, starter, context, plan)

    def inspect(self, request: InspectionRequest) -> ProjectInspection:
        request = self._conformance.validate_inspection_request(request)
        with self._guard(
            f"inspect view {request.project.name!r}",
            request.project.manifest,
        ):
            if self._process is not None:
                return self._conformance.validate_inspection(
                    request.project,
                    inspect_in_provider_process(self._process, request),
                )
            return self._conformance.inspect(self._local_provider(), request)

    def build(self, request: BuildRequest) -> BuildResult:
        request = self._conformance.validate_build_request(request)
        with self._guard(
            f"build view {request.project.name!r}",
            request.project.manifest,
        ):
            if self._process is not None:
                result = build_in_provider_process(self._process, request)
                result = self._conformance.validate_build_result(request, result)
            else:
                result = self._conformance.build(self._local_provider(), request)
        return replace(result, diagnostics=_with_tool_problem(result.diagnostics))

    def render(self, request: RenderRequest) -> RenderResult:
        if not self.can_render:
            raise ConfigurationError(f"View provider {self.key!r} has no render()")
        request = self._conformance.validate_render_request(request)
        with self._guard(f"render {request.source.as_posix()!r}"):
            if self._process is not None:
                result = render_in_provider_process(self._process, request)
                result = self._conformance.validate_render_result(request, result)
            else:
                result = self._conformance.render(
                    cast(RenderProvider, self._local_provider()),
                    request,
                )
        return replace(result, diagnostics=_with_tool_problem(result.diagnostics))

    def provenance(self) -> ProviderProvenance:
        """Identify the provider code and tool versions that build its views.

        The tool version comes from the latest availability check for the
        current tool environment. Builds check availability first, so a tool
        upgrade reaches the next build. An isolated provider installed from a
        directory also contributes a digest of its package files, so an edit
        to the provider reaches the next build.
        """
        availability = self._availability.get(current_tools().identity)
        return self._conformance.provenance(
            (availability or self.availability()).version,
            source_digest(self.source),
        )

    def _local_provider(self) -> ViewProvider:
        if self._provider is None:
            raise RuntimeError("Isolated provider has no in-process implementation")
        return self._provider


def _installed(requirement: str) -> bool:
    """Whether the extras `requirement` names are installed. A provider that
    loaded has its own package, so only an extra can be missing."""
    try:
        return not Requirement(requirement).extras or requirement_installed(requirement)
    except InvalidRequirement:
        return True


def _with_tool_problem(
    diagnostics: tuple[ProjectDiagnostic, ...],
) -> tuple[ProjectDiagnostic, ...]:
    """Name the notebook's failed pixi install beside a failed build or render.

    A tool the environment would provide is then missing, and the provider's
    own error names only the tool.
    """
    problem = current_tools().problem
    if problem is None or not any(item.severity == "error" for item in diagnostics):
        return diagnostics
    return (
        *diagnostics,
        ProjectDiagnostic(
            "pixi-environment-unavailable",
            "error",
            f"The notebook's pixi environment is unavailable: {problem}",
            "Fix the pixi error, then build the view again.",
        ),
    )


class ProviderRegistry:
    """Load installed entry points and isolate each registration's failures."""

    def __init__(
        self,
        candidates: tuple[ProviderCandidate, ...],
        requirements: Mapping[str, str] | None = None,
        *,
        isolate_operations: bool = False,
        extension_timeout: float = DEFAULT_PROVIDER_EXTENSION_TIMEOUT,
    ) -> None:
        if (
            isinstance(extension_timeout, bool)
            or not isinstance(extension_timeout, (int, float))
            or not math.isfinite(extension_timeout)
            or extension_timeout <= 0
        ):
            raise ValueError("Provider extension timeout must be finite and positive")
        self._lock = RLock()
        self._scan_lock = Lock()
        self._candidates = candidates
        self._requirements = dict(requirements or {})
        self._isolate_operations = isolate_operations
        self._extension_timeout = float(extension_timeout)
        self._providers: dict[str, _RegisteredProvider] | None = None
        self._diagnostics: tuple[ProviderDiagnostic, ...] | None = None
        self._conflicts: dict[str, tuple[ProviderCandidate, ...]] = {}
        self._runtime_errors: dict[str, dict[str, str]] = {}

    @classmethod
    def discover(
        cls,
        requirements: Mapping[str, str] | None = None,
    ) -> ProviderRegistry:
        candidates = []
        for point in entry_points(group=ENTRY_POINT_GROUP):
            distribution = point.dist
            candidates.append(
                ProviderCandidate(
                    registration=point.name,
                    distribution=(
                        distribution.name if distribution is not None else "unknown"
                    ),
                    version=(
                        distribution.version if distribution is not None else "unknown"
                    ),
                    entry_point=point,
                    source=working_tree_source(point),
                )
            )
        return cls(tuple(candidates), requirements, isolate_operations=True)

    def _scan(self) -> None:
        with self._lock:
            if self._providers is not None:
                return
        with self._scan_lock:
            with self._lock:
                if self._providers is not None:
                    return
            discovery_control = (
                current_provider_cancellation() or ProviderCancellation()
            )
            providers: dict[str, _RegisteredProvider] = {}
            diagnostics: list[ProviderDiagnostic | None] = [None] * len(
                self._candidates
            )
            grouped: dict[str, list[tuple[int, ProviderCandidate]]] = {}
            for index, candidate in enumerate(self._candidates):
                try:
                    grouped.setdefault(candidate.key, []).append((index, candidate))
                except ValueError as error:
                    diagnostics[index] = ProviderDiagnostic(
                        registration=candidate.registration,
                        distribution=candidate.distribution,
                        version=candidate.version,
                        provider_key=None,
                        error=str(error),
                        info=None,
                        availability=None,
                        starters=(),
                    )
            conflicts = {
                key: tuple(candidate for _, candidate in items)
                for key, items in grouped.items()
                if len(items) > 1
            }
            descriptions: dict[
                int,
                tuple[ViewProvider | None, ProviderProcessSpec | None, object, bool],
            ] = {}
            description_errors: dict[int, Exception] = {}
            external: list[tuple[int, ProviderProcessSpec]] = []
            for key, items in grouped.items():
                if len(items) > 1:
                    owners = ", ".join(
                        f"{item.distribution} {item.version}" for _, item in items
                    )
                    for index, item in items:
                        diagnostics[index] = ProviderDiagnostic(
                            registration=item.registration,
                            distribution=item.distribution,
                            version=item.version,
                            provider_key=key,
                            error=(
                                f"provider key {key!r} has multiple registrations: "
                                f"{owners}"
                            ),
                            info=None,
                            availability=None,
                            starters=(),
                        )
                    continue
                index, candidate = items[0]
                isolated = (
                    self._isolate_operations
                    and canonicalize_name(candidate.distribution)
                    != BUILTIN_PROVIDER_DISTRIBUTION
                )
                if isolated:
                    external.append(
                        (
                            index,
                            ProviderProcessSpec(
                                key,
                                candidate.registration,
                                candidate.distribution,
                                candidate.version,
                                candidate.entry_point.value,
                                tuple(str(path) for path in candidate.source),
                            ),
                        )
                    )
                    continue
                try:
                    implementation = cast(
                        ViewProvider,
                        candidate.entry_point.load(),
                    )
                    descriptions[index] = (
                        implementation,
                        None,
                        getattr(implementation, "info", None),
                        provider_methods(implementation),
                    )
                except Exception as error:
                    raise_process_cleanup(error)
                    if discovery_control.cancelled:
                        raise ProviderOperationCancelled(
                            "Provider discovery was cancelled"
                        ) from error
                    description_errors[index] = error

            if external:
                executor = ThreadPoolExecutor(
                    max_workers=min(_DISCOVERY_WORKERS, len(external)),
                    thread_name_prefix="marimo-studio-provider-discovery",
                )
                futures: dict[
                    Future[tuple[ProviderInfo, bool]],
                    tuple[int, ProviderProcessSpec],
                ] = {}
                cleanup_error = None
                cancellation_error: ProviderOperationCancelled | None = None
                try:
                    for index, process in external:
                        context = copy_context()

                        def describe(
                            selected: ProviderProcessSpec = process,
                            selected_context: Context = context,
                        ) -> tuple[ProviderInfo, bool]:
                            return selected_context.run(
                                describe_in_provider_process,
                                selected,
                                discovery_control,
                                self._extension_timeout,
                            )

                        futures[executor.submit(describe)] = (index, process)
                    for future in as_completed(futures):
                        index, process = futures[future]
                        try:
                            info, can_render = future.result()
                        except Exception as error:
                            cleanup = find_process_cleanup_error(error)
                            if cleanup is not None:
                                cleanup_error = cleanup_error or cleanup
                                discovery_control.cancel()
                            elif isinstance(error, ProviderOperationCancelled):
                                cancellation_error = cancellation_error or error
                            else:
                                description_errors[index] = error
                        else:
                            descriptions[index] = (None, process, info, can_render)
                finally:
                    executor.shutdown(
                        wait=True,
                        cancel_futures=(
                            cleanup_error is not None
                            or cancellation_error is not None
                            or discovery_control.cancelled
                        ),
                    )
                if cleanup_error is not None:
                    raise cleanup_error
                if cancellation_error is not None or discovery_control.cancelled:
                    raise ProviderOperationCancelled(
                        "Provider discovery was cancelled"
                    ) from cancellation_error

            for key, items in grouped.items():
                if len(items) > 1:
                    continue
                index, candidate = items[0]
                error = description_errors.get(index)
                if error is not None:
                    diagnostics[index] = ProviderDiagnostic(
                        registration=candidate.registration,
                        distribution=candidate.distribution,
                        version=candidate.version,
                        provider_key=key,
                        error=f"{type(error).__name__}: {error}",
                        info=None,
                        availability=None,
                        starters=(),
                    )
                    continue
                implementation, process, info, can_render = descriptions[index]
                try:
                    registered = _RegisteredProvider(
                        implementation,
                        candidate,
                        self,
                        self._requirements.get(
                            key,
                            f"{canonicalize_name(candidate.distribution)}"
                            f"=={candidate.version}",
                        ),
                        process,
                        info,
                        self._extension_timeout,
                        can_render=can_render,
                    )
                except Exception as error:
                    raise_process_cleanup(error)
                    if discovery_control.cancelled:
                        raise ProviderOperationCancelled(
                            "Provider discovery was cancelled"
                        ) from error
                    diagnostics[index] = ProviderDiagnostic(
                        registration=candidate.registration,
                        distribution=candidate.distribution,
                        version=candidate.version,
                        provider_key=key,
                        error=f"{type(error).__name__}: {error}",
                        info=None,
                        availability=None,
                        starters=(),
                    )
                else:
                    providers[key] = registered
                    diagnostics[index] = ProviderDiagnostic(
                        registration=candidate.registration,
                        distribution=candidate.distribution,
                        version=candidate.version,
                        provider_key=key,
                        error=None,
                        info=registered.info,
                        availability=None,
                        starters=(),
                    )
            if any(diagnostic is None for diagnostic in diagnostics):
                raise RuntimeError(
                    "Provider discovery did not classify every candidate"
                )
            with self._lock:
                if discovery_control.cancelled:
                    raise ProviderOperationCancelled("Provider discovery was cancelled")
                self._providers = providers
                self._conflicts = conflicts
                self._diagnostics = tuple(
                    cast(ProviderDiagnostic, diagnostic) for diagnostic in diagnostics
                )

    def _record_error(self, key: str, operation: str, error: Exception) -> None:
        with self._lock:
            message = f"{operation}: {type(error).__name__}: {error}"
            self._runtime_errors.setdefault(key, {})[operation] = message

    def _clear_error(self, key: str, operation: str) -> None:
        with self._lock:
            bucket = self._runtime_errors.get(key)
            if bucket is None:
                return
            bucket.pop(operation, None)
            if not bucket:
                self._runtime_errors.pop(key, None)

    def entry_module(self, key: str) -> str | None:
        """Return the module that registers ``key``, without loading it."""
        for candidate in self._candidates:
            with suppress(ValueError):
                if candidate.key == key:
                    return candidate.entry_point.module
        return None

    @property
    def ids(self) -> tuple[str, ...]:
        self._scan()
        with self._lock:
            assert self._providers is not None
            return tuple(sorted(self._providers))

    def get(self, key: str) -> _RegisteredProvider:
        self._scan()
        with self._lock:
            assert self._providers is not None
            provider = self._providers.get(key)
            conflict = self._conflicts.get(key)
            available = tuple(sorted(self._providers))
        if provider is not None:
            return provider
        if conflict:
            owners = ", ".join(
                f"{item.distribution} {item.version}" for item in conflict
            )
            raise ConfigurationError(
                f"View provider {key!r} has multiple registrations: {owners}"
            )
        raise ProviderNotFoundError(key, available=available)

    def diagnostics(self) -> tuple[ProviderDiagnostic, ...]:
        """Return finalized load, availability, and starter diagnostics."""
        self._scan()
        accepted = self.starter_records()
        starter_keys: dict[str, list[str]] = {}
        for provider, starter in accepted:
            starter_keys.setdefault(provider.key, []).append(
                starter_id(provider.key, starter.key)
            )
        availability = {key: self.get(key).availability() for key in self.ids}
        with self._lock:
            assert self._diagnostics is not None
            assert self._providers is not None
            diagnostics = self._diagnostics
            providers = dict(self._providers)
            runtime_errors = {
                key: dict(errors) for key, errors in self._runtime_errors.items()
            }
        records = []
        for diagnostic in diagnostics:
            key = diagnostic.provider_key
            errors = runtime_errors.get(key or "", {})
            installed = providers.get(key) if key else None
            records.append(
                ProviderDiagnostic(
                    registration=diagnostic.registration,
                    distribution=diagnostic.distribution,
                    version=diagnostic.version,
                    provider_key=key,
                    error=("; ".join(errors.values()) if errors else diagnostic.error),
                    info=installed.info if installed is not None else diagnostic.info,
                    availability=availability.get(key or ""),
                    starters=tuple(starter_keys.get(key or "", ())),
                )
            )
        return tuple(records)

    def validate_project(self, project: _Project) -> _Project:
        """Return ``project`` with options validated by its provider."""
        validated = self.get(project.provider)._conformance.validate_project(project)
        return cast(_Project, validated)

    def validate_profile(self, key: str, profile: object) -> BuildProfile:
        return self.get(key)._conformance.validate_profile(profile)

    def starter_records(
        self,
    ) -> tuple[tuple[_RegisteredProvider, ProviderStarter], ...]:
        """Return provider-local starters from healthy installed providers."""
        self._scan()
        with self._lock:
            assert self._providers is not None
            providers = tuple(self._providers[key] for key in sorted(self._providers))
        if not providers:
            return ()
        with ThreadPoolExecutor(
            max_workers=min(_STARTER_WORKERS, len(providers)),
            thread_name_prefix="marimo-studio-provider-starters",
        ) as executor:
            futures: list[
                tuple[_RegisteredProvider, Future[tuple[ProviderStarter, ...]]]
            ] = []
            for provider in providers:
                context = copy_context()

                def starters(
                    selected: _RegisteredProvider = provider,
                    selected_context: Context = context,
                ) -> tuple[ProviderStarter, ...]:
                    return selected_context.run(selected.starters)

                futures.append((provider, executor.submit(starters)))
            return tuple(
                (provider, starter)
                for provider, future in futures
                for starter in future.result()
            )


_REGISTRY: ProviderRegistry | None = None
_REGISTRY_LOCK = Lock()
_SELECTED: ContextVar[ProviderRegistry | None] = ContextVar(
    "marimo_studio_provider_registry", default=None
)


@contextmanager
def selected_registry(registry: ProviderRegistry) -> Generator[None]:
    """Resolve providers from ``registry`` in this context and its tasks."""
    token = _SELECTED.set(registry)
    try:
        yield
    finally:
        _SELECTED.reset(token)


def provider_registry() -> ProviderRegistry:
    """Return the selected registry, or the process-wide one."""
    global _REGISTRY
    selected = _SELECTED.get()
    if selected is not None:
        return selected
    if _REGISTRY is None:
        with _REGISTRY_LOCK:
            if _REGISTRY is None:
                _REGISTRY = ProviderRegistry.discover(BUILTIN_PROVIDER_REQUIREMENTS)
    return _REGISTRY
