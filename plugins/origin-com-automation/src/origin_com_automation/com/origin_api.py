"""Public Origin controller. All adapters share one runtime and STA worker."""

from .analysis import AnalysisOperations
from .graphs import GraphOperations
from .imports import ImportOperations
from .matrix_images import MatrixImageOperations
from .project_objects import ProjectObjectOperations
from .projects import ProjectOperations
from .runtime import is_origin_process_name

__all__ = ["OriginController", "is_origin_process_name"]


class OriginController(
    ProjectOperations,
    ImportOperations,
    MatrixImageOperations,
    ProjectObjectOperations,
    GraphOperations,
    AnalysisOperations,
):
    """Expose a single session across all Origin operations."""
