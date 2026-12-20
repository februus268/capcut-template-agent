"""Errors that can be displayed in Vietnamese or English."""


class LocalizedError(RuntimeError):
    def __init__(self, vietnamese: str, english: str) -> None:
        super().__init__(vietnamese, english)
        self.vietnamese = vietnamese
        self.english = english

    def __str__(self) -> str:
        return self.vietnamese
