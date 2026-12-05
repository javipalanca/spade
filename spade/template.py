import logging
from abc import ABCMeta
from typing import TYPE_CHECKING

from .message import MessageBase

logger = logging.getLogger("spade.Template")


# TODO: Include regex in templates


class BaseTemplate(metaclass=ABCMeta):
    """Template operators"""

    if TYPE_CHECKING:  # defined by every template (Template gets it from MessageBase)

        def match(self, message: MessageBase) -> bool: ...

    def __and__(self, other: "BaseTemplate") -> "BaseTemplate":
        """Implementation of & operator"""
        if not issubclass(other.__class__, BaseTemplate):
            raise TypeError("Expressions must be of class Template")
        return ANDTemplate(self, other)

    def __iand__(self, other: "BaseTemplate") -> "BaseTemplate":
        """Implementation of &= operator"""
        return self & other

    def __or__(self, other: "BaseTemplate") -> "BaseTemplate":
        """Implementation of | operator"""
        if not issubclass(other.__class__, BaseTemplate):
            raise TypeError("Expressions must be of class Template")
        return ORTemplate(self, other)

    def __ior__(self, other: "BaseTemplate") -> "BaseTemplate":
        """Implementation of |= operator"""
        return self | other

    def __xor__(self, other: "BaseTemplate") -> "BaseTemplate":
        """Implementation of ^ operator"""
        if not issubclass(other.__class__, BaseTemplate):
            raise TypeError("Expressions must be of class Template")
        return XORTemplate(self, other)

    def __ixor__(self, other: "BaseTemplate") -> "BaseTemplate":
        """Implementation of ^= operator"""
        return self ^ other

    def __invert__(self) -> "BaseTemplate":
        """Implementation of ~ operator"""
        return NOTTemplate(self)


class NOTTemplate(BaseTemplate):
    """ """

    __slots__ = "expr"

    def __init__(self, expr: BaseTemplate) -> None:
        self.expr = expr

    def match(self, message: MessageBase) -> bool:
        """ """
        return not (self.expr.match(message))


class ORTemplate(BaseTemplate):
    """ """

    __slots__ = ("expr1", "expr2")

    def __init__(self, expr1: BaseTemplate, expr2: BaseTemplate) -> None:
        self.expr1 = expr1
        self.expr2 = expr2

    def match(self, message: MessageBase) -> bool:
        """ """
        return self.expr1.match(message) | self.expr2.match(message)


class ANDTemplate(BaseTemplate):
    """ """

    __slots__ = ("expr1", "expr2")

    def __init__(self, expr1: BaseTemplate, expr2: BaseTemplate) -> None:
        self.expr1 = expr1
        self.expr2 = expr2

    def match(self, message: MessageBase) -> bool:
        """ """
        return self.expr1.match(message) & self.expr2.match(message)


class XORTemplate(BaseTemplate):
    """ """

    __slots__ = ("expr1", "expr2")

    def __init__(self, expr1: BaseTemplate, expr2: BaseTemplate) -> None:
        self.expr1 = expr1
        self.expr2 = expr2

    def match(self, message: MessageBase) -> bool:
        """ """
        return self.expr1.match(message) ^ self.expr2.match(message)


class Template(BaseTemplate, MessageBase):
    """Template for message matching"""

    def __str__(self) -> str:
        s = f'<template to="{self.to}" from="{self.sender}" thread="{self.thread}" metadata={self._metadata}>'
        if self.body:
            s += "\n" + self.body + "\n"
        s += "</template>"
        return s
