"""In-process Nest project wiring with real adapters for integration tests.

Only the document processor is injected. Passthrough copying, discovery, filesystem,
manifest, output, orphan, index and metadata services are the real implementations,
so tests observe persisted project state rather than mock calls.
"""

import logging
from pathlib import Path
from typing import Any

from nest.adapters.file_discovery import FileDiscoveryAdapter
from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.adapters.passthrough_processor import PassthroughProcessor
from nest.adapters.protocols import DocumentProcessorProtocol
from nest.core.models import ProcessingResult
from nest.services.discovery_service import DiscoveryService
from nest.services.index_service import IndexService
from nest.services.manifest_service import ManifestService
from nest.services.metadata_service import MetadataExtractorService
from nest.services.orphan_service import OrphanService
from nest.services.output_service import OutputMirrorService
from nest.services.sync_service import SyncService


class ScriptedProcessor:
    """Converts sources to markdown; fails or raises for configured file names.

    ``process`` records every attempted file name, in order, in ``attempted``.
    """

    def __init__(
        self,
        fail: dict[str, str] | None = None,
        crash: dict[str, str] | None = None,
        skip: dict[str, str] | None = None,
    ) -> None:
        self.fail = fail or {}
        self.crash = crash or {}
        self.skip = skip or {}
        self.attempted: list[str] = []

    def process(self, source: Path, output: Path) -> ProcessingResult:
        self.attempted.append(source.name)
        if source.name in self.crash:
            raise RuntimeError(self.crash[source.name])
        if source.name in self.fail:
            return ProcessingResult(
                source_path=source, status="failed", error=self.fail[source.name]
            )
        if source.name in self.skip:
            return ProcessingResult(
                source_path=source, status="skipped", error=self.skip[source.name]
            )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(f"Converted {source.name}")
        return ProcessingResult(source_path=source, status="success", output_path=output)


def build_sync_service(
    project_root: Path,
    processor: DocumentProcessorProtocol,
    error_logger: logging.LoggerAdapter[logging.Logger] | None = None,
    **collaborators: Any,
) -> SyncService:
    """Create the manifest (if absent) and sources directory, then wire a real SyncService.

    ``collaborators`` are the optional LLM and vision arguments of ``SyncService``.
    """
    sources = project_root / "_nest_sources"
    sources.mkdir(exist_ok=True)

    filesystem = FileSystemAdapter()
    manifest = ManifestAdapter()
    if not manifest.exists(project_root):
        manifest.create(project_root)

    return SyncService(
        discovery=DiscoveryService(file_discovery=FileDiscoveryAdapter(), manifest=manifest),
        output=OutputMirrorService(
            filesystem=filesystem,
            processor=processor,
            passthrough_processor=PassthroughProcessor(),
        ),
        manifest=ManifestService(
            manifest=manifest,
            project_root=project_root,
            raw_inbox=sources,
            output_dir=project_root / "_nest_context",
        ),
        orphan=OrphanService(filesystem=filesystem, manifest=manifest, project_root=project_root),
        index=IndexService(filesystem=filesystem, project_root=project_root),
        metadata=MetadataExtractorService(filesystem=filesystem, project_root=project_root),
        project_root=project_root,
        error_logger=error_logger,
        **collaborators,
    )
