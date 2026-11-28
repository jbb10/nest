"""In-process Nest project wiring with real adapters for integration tests.

Only the document processor is injected. Discovery, filesystem, manifest, output,
orphan, index and metadata services are the real implementations, so tests observe
persisted project state rather than mock calls.
"""

from pathlib import Path

from nest.adapters.file_discovery import FileDiscoveryAdapter
from nest.adapters.filesystem import FileSystemAdapter
from nest.adapters.manifest import ManifestAdapter
from nest.adapters.protocols import DocumentProcessorProtocol
from nest.services.discovery_service import DiscoveryService
from nest.services.index_service import IndexService
from nest.services.manifest_service import ManifestService
from nest.services.metadata_service import MetadataExtractorService
from nest.services.orphan_service import OrphanService
from nest.services.output_service import OutputMirrorService
from nest.services.sync_service import SyncService


def build_sync_service(project_root: Path, processor: DocumentProcessorProtocol) -> SyncService:
    """Create the manifest and sources directory, then wire a real SyncService."""
    sources = project_root / "_nest_sources"
    sources.mkdir(exist_ok=True)

    filesystem = FileSystemAdapter()
    manifest = ManifestAdapter()
    manifest.create(project_root)

    return SyncService(
        discovery=DiscoveryService(file_discovery=FileDiscoveryAdapter(), manifest=manifest),
        output=OutputMirrorService(filesystem=filesystem, processor=processor),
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
    )
