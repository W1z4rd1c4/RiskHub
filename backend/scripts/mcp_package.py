"""Source checkout entry point for the private packaging tool shipped with RiskHub."""

from app.integrations.mcp.packaging import main, package

__all__ = ["main", "package"]

if __name__ == "__main__":
    main()
