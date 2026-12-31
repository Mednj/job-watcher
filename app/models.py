import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.employer_catalog import EMPLOYERS
from app.matching import score

Source = Literal[
    "linkedin",
    "hellowork",
    "apec",
    "glassdoor",
    "indeed",
    "jobteaser",
    "monster",
    "wttj",
    "francetravail",
    "polytech",
    "quirecrute",
    "stationf",
    "amazon",
    "worldline",
    "deezer",
    "ubisoft",
    "sanofi",
    "bcg",
    "schneider",
    "airbus",
    "alstom",
    "apple",
    "hp",
    "pwc",
    "kyndryl",
    "microsoft",
    "technipfmc",
    "stryker",
    "ey",
    "slb",
    "lilly",
    "iqvia",
    "adobe",
    "siemens",
    "google",
    "salesforce",
    "datadog",
    "backmarket",
    "qonto",
    "wavestone",
]
SOURCES = (
    "linkedin",
    "hellowork",
    "apec",
    "glassdoor",
    "indeed",
    "jobteaser",
    "monster",
    "wttj",
    "francetravail",
    "polytech",
    "quirecrute",
    "stationf",
    *EMPLOYERS,
)


class SearchInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    sources: list[Source] = Field(default_factory=lambda: ["linkedin", "hellowork"], min_length=1)
    source: Source | None = Field(default=None, exclude=True)
    keywords: str = Field(min_length=1, max_length=200)
    location: str = Field(default="France", min_length=1, max_length=120)
    contract: Literal["any", "CDI", "CDD", "Alternance", "Stage", "Freelance"] = "any"
    experience: Literal["any", "entry", "experienced"] = "any"
    exclude_keywords: list[str] = Field(default_factory=list, max_length=30)
    # The search's own equivalent terms: a title containing any of them is a full match.
    synonyms: list[str] = Field(default_factory=list, max_length=30)
    interval_seconds: int = Field(default=60, ge=30, le=3600)
    enabled: bool = True
    # The owner's priority companies (normalized names), filled in by the store and never
    # saved with the search: every internship from them is alerted, whatever its title.
    priority_companies: list[str] = Field(default_factory=list, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_source(cls, value):
        if isinstance(value, dict) and "sources" not in value and value.get("source"):
            value = {**value, "sources": [value["source"]]}
        return value

    @field_validator("sources")
    @classmethod
    def unique_sources(cls, value):
        return list(dict.fromkeys(value))

    def for_source(self, source: Source):
        return self.model_copy(update={"source": source})

    @field_validator("name", "keywords", "location")
    @classmethod
    def trim(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Must not be blank")
        return value

    @field_validator("exclude_keywords", "synonyms")
    @classmethod
    def clean_exclusions(cls, values):
        result = list(dict.fromkeys(x.strip() for x in values if x.strip()))
        if any(len(x) > 80 for x in result):
            raise ValueError("Each term must be 80 characters or shorter")
        return result


def normalize(value: str) -> str:
    return " ".join(
        "".join(c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c))
        .casefold()
        .split()
    )


@dataclass
class Job:
    source: str
    source_id: str
    title: str
    company: str
    location: str
    url: str
    contract: str = "Not listed"
    published_at: str | None = None
    published_precision: str | None = None
    published_label: str = ""

    @property
    def key(self):
        return f"{self.source}:{self.source_id}"

    def matches(self, search: SearchInput) -> bool:
        """True when the job should be alerted (a strong or possible match)."""
        return self.match_tier(search) in ("strong", "possible")

    def match_tier(self, search: SearchInput) -> str | None:
        """'strong', 'possible', 'near' (dashboard only) or None (irrelevant)."""
        text = normalize(f"{self.title} {self.company} {self.location}")
        if any(normalize(keyword) in text for keyword in search.exclude_keywords):
            return None
        title = normalize(self.title)
        if search.contract == "Stage":
            contract = normalize(self.contract)
            internship_label = contract in ("stage", "internship", "intern", "traineeship")
            unknown_contract = contract in ("", "not listed", "unknown", "non renseigne")
            internship_title = re.search(
                r"(?<!\w)(?:stage|stagiaire|internship|intern|pfe)(?!\w)", title
            )
            senior_title = re.search(
                r"(?<!\w)(?:senior|sr\.?|lead|principal|staff|confirme|experimente)(?!\w)",
                title,
            )
            other_contract_title = re.search(
                r"(?<!\w)(?:cdi|cdd|freelance|contractor|alternance|apprenticeship)(?!\w)",
                title,
            )
            # Guest search results can ignore the requested contract. Unknown
            # contracts need explicit internship evidence; contradictory labels fail closed.
            if senior_title or not (
                internship_label
                or (unknown_contract and internship_title and not other_contract_title)
            ):
                return None
            # A priority company's internships are wanted whatever the wording.
            if search.priority_companies and normalize(self.company) in search.priority_companies:
                return "strong"
        keyword = normalize(search.keywords)
        if keyword == "it":
            terms = (
                "informatique",
                "it",
                "cloud",
                "devops",
                "dev ops",
                "data",
                "developpeur",
                "developpement informatique",
                "developpement logiciel",
                "developpement web",
                "developer",
                "software",
                "logiciel",
                "systeme",
                "systemes",
                "reseau",
                "reseaux",
                "network",
                "cybersecurite",
                "cybersecurity",
                "sre",
                "support technique",
                "technicien support",
                "qa",
                "testeur",
                "web",
                "full stack",
                "fullstack",
                "backend",
                "frontend",
                "database",
                "business intelligence",
            )
            matched = any(
                re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", title) for term in terms
            )
            tier = "strong" if matched else score(self.title, "", search.synonyms)[0]
        else:
            # Judge the title, never the location, so a tourism role in Saint-Cloud is not
            # a "cloud" job. Word forms and equivalent terms are normalized (app/matching.py).
            tier = score(self.title, search.keywords, search.synonyms)[0]
        if (
            tier
            and (
                self.source in (
                    "hellowork", "wttj", "francetravail", "polytech", "quirecrute", "stationf",
                )
                or self.source in EMPLOYERS
            )
            and search.contract not in ("any", "Stage")
            and normalize(self.contract) != normalize(search.contract)
        ):
            return None
        return tier

    def to_dict(self):
        return asdict(self)


class ApplicationUpdate(BaseModel):
    applied: bool = Field(strict=True)


ApplicationStatus = Literal[
    "applied", "interviewing", "offer_received", "accepted", "rejected", "withdrawn"
]


class TrackingCreate(BaseModel):
    applied_on: date | None = None


class TrackingUpdate(TrackingCreate):
    status: ApplicationStatus
    notes: str = Field(default="", max_length=5000)
    version: int = Field(ge=1)


class TrackingStatusUpdate(BaseModel):
    """What an automation may change: the progress, never notes or dates."""

    status: Literal["applied", "interviewing", "offer_received", "rejected"]
    version: int = Field(ge=1)


class DiagnosisSwitch(BaseModel):
    enabled: bool


class RecruiterBan(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value):
        value = value.strip()
        if not normalize(value) or normalize(value) in ("not listed", "unknown"):
            raise ValueError("Enter an identifiable company name")
        return value


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("username")
    @classmethod
    def clean_username(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Username is required")
        return value


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=10, max_length=256)


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterInput(BaseModel):
    """Self sign-up: an email address (new form) or a username (older clients)."""

    email: str | None = Field(default=None, max_length=254)
    username: str | None = Field(
        default=None, min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$"
    )
    password: str = Field(min_length=10, max_length=256)
    privacy_accepted: bool = False

    @field_validator("email")
    @classmethod
    def clean_email(cls, value):
        if value is None:
            return None
        value = value.strip().lower()
        if not EMAIL_PATTERN.match(value):
            raise ValueError("Enter a valid email address")
        return value

    @model_validator(mode="after")
    def need_identity(self):
        if not self.email and not self.username:
            raise ValueError("Enter your email address")
        if not self.privacy_accepted:
            raise ValueError("Read the privacy notice and tick the box to create an account")
        return self


class PasswordForgotten(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    language: Literal["en", "fr"] = "en"

    @field_validator("email")
    @classmethod
    def clean_email(cls, value):
        value = value.strip().lower()
        if not EMAIL_PATTERN.match(value):
            raise ValueError("Enter a valid email address")
        return value


class PasswordReset(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=10, max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)


class SynonymInput(BaseModel):
    terms: list[str] = Field(min_length=1, max_length=10)


class SearchAlertsInput(BaseModel):
    enabled: bool


class TelegramSettings(BaseModel):
    bot_token: str = Field(default="", max_length=256)
    chat_id: str = Field(default="", max_length=128)
