from pydantic import AliasChoices, Field

DEFAULT_DATABASE_URL = "postgresql+asyncpg://riskhub:riskhub@db:5432/riskhub"


class DatabaseSettingsMixin:
    # Database
    database_url: str = DEFAULT_DATABASE_URL
    e2e_sqlalchemy_echo: bool | None = Field(
        default=None,
        validation_alias=AliasChoices("E2E_SQLALCHEMY_ECHO", "e2e_sqlalchemy_echo"),
    )
    database_url_file: str | None = Field(
        default=None,
        validation_alias=AliasChoices("DATABASE_URL_FILE", "database_url_file"),
        exclude=True,
        repr=False,
    )
    pool_size: int = Field(
        default=5,
        ge=1,
        le=200,
        validation_alias=AliasChoices("DB_POOL_SIZE", "db_pool_size", "POOL_SIZE", "pool_size"),
    )
    max_overflow: int = Field(
        default=10,
        ge=0,
        le=200,
        validation_alias=AliasChoices("DB_MAX_OVERFLOW", "db_max_overflow", "MAX_OVERFLOW", "max_overflow"),
    )
    pool_timeout_seconds: int = Field(
        default=30,
        ge=1,
        le=300,
        validation_alias=AliasChoices(
            "DB_POOL_TIMEOUT_SECONDS",
            "db_pool_timeout_seconds",
            "POOL_TIMEOUT_SECONDS",
            "pool_timeout_seconds",
        ),
    )
    command_timeout_seconds: int = Field(
        default=30,
        ge=1,
        le=600,
        validation_alias=AliasChoices(
            "DB_COMMAND_TIMEOUT_SECONDS",
            "db_command_timeout_seconds",
            "COMMAND_TIMEOUT_SECONDS",
            "command_timeout_seconds",
        ),
    )
    statement_timeout_ms: int = Field(
        default=30000,
        ge=100,
        le=600000,
        validation_alias=AliasChoices(
            "DB_STATEMENT_TIMEOUT_MS",
            "db_statement_timeout_ms",
            "STATEMENT_TIMEOUT_MS",
            "statement_timeout_ms",
        ),
    )
    lock_timeout_ms: int = Field(
        default=5000,
        ge=100,
        le=300000,
        validation_alias=AliasChoices(
            "DB_LOCK_TIMEOUT_MS",
            "db_lock_timeout_ms",
            "LOCK_TIMEOUT_MS",
            "lock_timeout_ms",
        ),
    )
    idle_in_transaction_session_timeout_ms: int = Field(
        default=60000,
        ge=1000,
        le=600000,
        validation_alias=AliasChoices(
            "DB_IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS",
            "db_idle_in_transaction_session_timeout_ms",
            "IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS",
            "idle_in_transaction_session_timeout_ms",
        ),
    )
