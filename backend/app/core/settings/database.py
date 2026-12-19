from pydantic import AliasChoices, Field

DEFAULT_DATABASE_URL = "postgresql+asyncpg://riskhub:riskhub@db:5432/riskhub"


class DatabaseSettingsMixin:
    # Database
    database_url: str = Field(default=DEFAULT_DATABASE_URL, exclude=True, repr=False)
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
    db_pool_size: int = Field(
        default=5,
        ge=1,
        validation_alias=AliasChoices("DB_POOL_SIZE", "db_pool_size"),
    )
    db_max_overflow: int = Field(
        default=5,
        ge=0,
        validation_alias=AliasChoices("DB_MAX_OVERFLOW", "db_max_overflow"),
    )
    db_pool_timeout: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("DB_POOL_TIMEOUT", "db_pool_timeout"),
    )
    db_pool_recycle: int = Field(
        default=1800,
        ge=60,
        validation_alias=AliasChoices("DB_POOL_RECYCLE", "db_pool_recycle"),
    )
    db_command_timeout: int = Field(
        default=30,
        ge=1,
        validation_alias=AliasChoices("DB_COMMAND_TIMEOUT", "db_command_timeout"),
    )
    db_statement_timeout_ms: int = Field(
        default=30000,
        ge=100,
        validation_alias=AliasChoices("DB_STATEMENT_TIMEOUT_MS", "db_statement_timeout_ms"),
    )
    db_lock_timeout_ms: int = Field(
        default=10000,
        ge=100,
        validation_alias=AliasChoices("DB_LOCK_TIMEOUT_MS", "db_lock_timeout_ms"),
    )
    db_idle_in_transaction_session_timeout_ms: int = Field(
        default=60000,
        ge=1000,
        validation_alias=AliasChoices(
            "DB_IDLE_IN_TRANSACTION_SESSION_TIMEOUT_MS",
            "db_idle_in_transaction_session_timeout_ms",
        ),
    )
