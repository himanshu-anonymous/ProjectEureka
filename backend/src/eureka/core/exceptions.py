"""Domain exceptions for Project EUREKA."""


class DataValidationError(ValueError):
    """Raised when required scoring metrics, normalization bounds, or district baselines fail validation."""
