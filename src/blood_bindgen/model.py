"""What a C header declares, independent of clang and of Blood syntax."""

from dataclasses import dataclass, field


class Failure(Exception):
    """An error reported to the caller as JSON."""

    def __init__(self, error: str, fix: str, details: list[str] | None = None, code: int = 2):
        super().__init__(error)
        self.error, self.fix, self.details, self.code = error, fix, details or [], code


@dataclass(frozen=True)
class Scalar:
    kind: str  # i8..u64, f32, f64, bool, long, ulong, size_t, ssize_t, off_t
    size: int


@dataclass(frozen=True)
class Array:
    element: object
    count: int


@dataclass(frozen=True)
class Record:
    name: str


@dataclass(frozen=True)
class Void:
    """A pointee that Blood cannot describe: void, unions, functions."""


@dataclass(frozen=True)
class Pointer:
    const: bool
    target: object


@dataclass(frozen=True)
class Address:
    """A pointer stored inside a struct."""

    size: int = 8


@dataclass(frozen=True)
class Callback:
    args: tuple
    result: object | None


@dataclass(frozen=True)
class CString:
    pass


@dataclass(frozen=True)
class Param:
    name: str
    how: str  # see blood.PARAMS
    type: object = None


@dataclass
class Function:
    name: str
    symbol: str  # differs from the name if the header renames it with __asm__
    params: list[Param]
    result: object | None


@dataclass
class Struct:
    name: str
    c_name: str
    size: int
    align: int
    fields: list[tuple[str, object]]


@dataclass
class Constant:
    name: str
    kind: str  # an integer Scalar.kind, or "string"
    value: int | bytes


@dataclass
class Library:
    structs: dict[str, Struct] = field(default_factory=dict)
    opaque: dict[str, bool] = field(default_factory=dict)  # a dict keeps insertion order
    functions: list[Function] = field(default_factory=list)
    constants: list[Constant] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
