"""Exceptions for the kernel layer."""


class KernelError(RuntimeError):
    """Raised when a kernel operation fails or produces an invalid result."""


class SelectorError(KernelError):
    """Raised when a geometry selector spec is invalid or selects nothing."""
