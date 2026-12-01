"""People data. CSV loading and validation arrive in milestone 2."""

from dataclasses import dataclass


@dataclass
class Person:
    first_name: str
    last_name: str
    title: str
    company: str
    full_name: str = ""
    image_file_name: str = ""
    headshot: str = ""

    @property
    def display_name(self) -> str:
        """Name line on the card. Rendered exactly as given, never title-cased."""
        return self.full_name or f"{self.first_name} {self.last_name}"
