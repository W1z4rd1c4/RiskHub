from . import archive, breaches, detail, due_soon, overdue, restore, update
from . import create as create  # registers POST "" on the list router, which must own the "" routes
from .list import router

router.include_router(breaches.router)
router.include_router(overdue.router)
router.include_router(due_soon.router)
router.include_router(detail.router)
router.include_router(update.router)
router.include_router(archive.router)
router.include_router(restore.router)

__all__ = ["router"]
