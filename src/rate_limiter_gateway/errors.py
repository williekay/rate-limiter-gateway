"""Typed errors. ValidationError subclasses ValueError and NotFoundError
subclasses KeyError so existing callers catching the builtins keep working."""


class GatewayError(Exception):
    """Base class for gateway errors."""
    status = 500
    code = "gateway_error"


class ValidationError(GatewayError, ValueError):
    status = 400
    code = "validation_error"


class NotFoundError(GatewayError, KeyError):
    status = 404
    code = "not_found"


class ConfigError(GatewayError, ValueError):
    status = 500
    code = "config_error"
