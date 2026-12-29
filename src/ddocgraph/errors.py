"""Exception types shared across ddocgraph."""


class ConfigError(Exception):
    """Missing, unknown or invalid configuration."""


class BuildError(Exception):
    """A build failed; the live database is left untouched."""


class EmbeddingError(Exception):
    """The embedding service failed or returned unusable vectors."""
