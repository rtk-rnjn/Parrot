# core/utils/database/schema_type.py

from typing import Any, Literal, Self, TypedDict

type BsonType = Literal[
    "double",
    "string",
    "object",
    "array",
    "binData",
    "objectId",
    "bool",
    "date",
    "null",
    "regex",
    "javascript",
    "int",
    "timestamp",
    "long",
    "decimal",
    "minKey",
    "maxKey",
    "number",
]

type JsonType = Literal["object", "array", "number", "boolean", "string", "null"]

type Number = int | float


class Schema(TypedDict, total=False):
    bsonType: BsonType | list[BsonType]
    type: JsonType | list[JsonType]
    enum: list[Any]
    title: str
    description: str

    allOf: list[Self]
    anyOf: list[Self]
    oneOf: list[Self]

    properties: dict[str, Self]
    patternProperties: dict[str, Self]
    additionalProperties: bool | Self
    required: list[str]
    minProperties: int
    maxProperties: int
    dependencies: dict[str, list[str] | Self]

    items: Self | list[Self]
    additionalItems: bool | Self
    minItems: int
    maxItems: int
    uniqueItems: bool

    minimum: Number
    maximum: Number
    exclusiveMinimum: bool
    exclusiveMaximum: bool
    multipleOf: Number

    minLength: int
    maxLength: int
    pattern: str
