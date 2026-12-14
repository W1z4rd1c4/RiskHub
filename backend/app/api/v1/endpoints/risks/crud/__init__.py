from . import archive, detail, restore, update
from . import create as create  # registers POST "" on the list router, which must own the "" routes
from .list import router

router.include_router(detail.router)
router.include_router(update.router)
router.include_router(archive.router)
router.include_router(restore.router)

__all__ = ["router"]
