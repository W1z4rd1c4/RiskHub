"""
Master seed script to populate all development/demo data in the correct order.

Usage:
    python -m scripts.seed_all
    SEED_E2E_DATA=true python -m scripts.seed_all
"""

import asyncio
import os
import sys

# Ensure backend root is importable when executed directly as `python scripts/seed_all.py`.
_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

async def seed_all() -> None:
    from app.db.seed import seed_database

    print("=" * 60)
    print("SEEDING DATABASE")
    print("=" * 60)

    print(
        "\n1. Seeding canonical roles, permissions, risk types, ICT parameters, "
        "departments, demo users, and baseline register data..."
    )
    await seed_database()

    # Optional: deterministic E2E fixture seeding
    if os.environ.get("SEED_E2E_DATA", "").lower() == "true":
        print("\n2. Seeding E2E test data...")
        print("   (E2E scripts reuse existing users and departments from base seed)")
        from scripts.seed_e2e_all import seed_e2e_all

        e2e_status = await seed_e2e_all()
        if e2e_status != 0:
            raise RuntimeError("E2E seeding failed. Resolve prerequisites/errors and rerun.")

    print("\n" + "=" * 60)
    print("ALL DATA SEEDED SUCCESSFULLY!")
    print("=" * 60)
    print("\nDemo accounts use the @riskhub.local personas defined in backend/app/db/seed_data.py.")


if __name__ == "__main__":
    asyncio.run(seed_all())
