from datetime import date as Date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


# ---------- Auth ----------
class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    email: str


# ---------- Debates ----------
Side = Literal["正方", "反方", "BOTH"]


class DebateBase(BaseModel):
    topic: str = Field(min_length=1, max_length=2000)
    side: Optional[Side] = None
    team_a: Optional[str] = None
    team_b: Optional[str] = None
    competition: Optional[str] = None
    round: Optional[str] = None
    date: Optional[Date] = None
    transcript: str = Field(min_length=1)


# Future-date guard is applied only on user input (Create/Update), not on
# response models — a strict validator on output would 500 the GET if the DB
# ever contains a future date.
class DebateCreate(DebateBase):
    @field_validator("date")
    @classmethod
    def _no_future(cls, v: Optional[Date]) -> Optional[Date]:
        if v and v > Date.today():
            raise ValueError("date cannot be in the future")
        return v


class DebateUpdate(BaseModel):
    topic: Optional[str] = Field(default=None, min_length=1, max_length=2000)
    side: Optional[Side] = None
    team_a: Optional[str] = None
    team_b: Optional[str] = None
    competition: Optional[str] = None
    round: Optional[str] = None
    date: Optional[Date] = None
    transcript: Optional[str] = Field(default=None, min_length=1)

    @field_validator("date")
    @classmethod
    def _no_future(cls, v: Optional[Date]) -> Optional[Date]:
        if v and v > Date.today():
            raise ValueError("date cannot be in the future")
        return v


class DebateSection(BaseModel):
    id: int
    side: Optional[str] = None
    section: str
    speaker: Optional[str] = None
    text: str
    position: int


class Definition(BaseModel):
    id: int
    side: Side
    term: str
    definition: str


class DebateSpeaker(BaseModel):
    raw_label: str
    role: Optional[str] = None
    side: Optional[str] = None
    speaker_name: Optional[str] = None


class DebateOut(DebateBase):
    id: int
    keywords: list[str] = []
    sections: list[DebateSection] = []
    definitions: list[Definition] = []
    speakers: list[DebateSpeaker] = []
    created_at: Optional[str] = None


class DebateListItem(BaseModel):
    id: int
    topic: str
    side: Optional[str] = None
    team_a: Optional[str] = None
    team_b: Optional[str] = None
    competition: Optional[str] = None
    round: Optional[str] = None
    date: Optional[Date] = None
    score: Optional[float] = None


# ---------- Scripts ----------
ScriptMode = Literal["outline", "evidence", "a2s", "brainstorm"]


class ScriptRequest(BaseModel):
    mode: ScriptMode
    motion: str = Field(min_length=1)
    side: Optional[Side] = None
    bullets: Optional[list[str]] = None
    session_id: Optional[int] = None
    answers: Optional[dict[str, str]] = None


class Citation(BaseModel):
    debate_id: int
    excerpt: str
    topic: Optional[str] = None
    competition: Optional[str] = None


class OutlineArgument(BaseModel):
    title: str
    points: list[str]
    citations: list[Citation] = []


class ScriptResponse(BaseModel):
    mode: ScriptMode
    arguments: Optional[list[OutlineArgument]] = None
    script: Optional[str] = None
    ideas: Optional[list[str]] = None
    evidence: Optional[list[Citation]] = None
    needs_clarification: bool = False
    questions: Optional[list[str]] = None
    session_id: Optional[int] = None


# ---------- Schedule ----------
class CompetitionCreate(BaseModel):
    name: str = Field(min_length=1)
    motion: Optional[str] = None
    side: Optional[Side] = None
    starts_at: datetime
    ends_at: Optional[datetime] = None
    location: Optional[str] = None
    notes: Optional[str] = None


class CompetitionOut(CompetitionCreate):
    id: int
    prep_blocks: list["PrepBlockOut"] = []


class PrepBlockOut(BaseModel):
    id: int
    competition_id: int
    starts_at: datetime
    ends_at: datetime
    label: Optional[str] = None


class CalendarEvent(BaseModel):
    id: str
    title: str
    start: datetime
    end: Optional[datetime] = None
    color: Optional[str] = None
    extendedProps: dict = {}


# ---------- Practice ----------
PRACTICE_MAX_SCORE = 5


class FeedbackDimension(BaseModel):
    score: int = Field(ge=1, le=PRACTICE_MAX_SCORE)
    # Surfaced to the UI so it can render "3/5" instead of just "3".
    max_score: int = PRACTICE_MAX_SCORE
    reason: str


AnnotationKind = Literal["good", "bad"]

# Allowed problem categories. Free practice can flag the four universal
# categories; rebuttal practice additionally allows "irrelevant" and
# "mitigation" (which only make sense against an opponent argument).
AnnotationCategory = Literal[
    "redundant", "contradiction", "vague", "fallacy", "irrelevant", "mitigation"
]


class TranscriptAnnotation(BaseModel):
    """A pointer at a verbatim slice of the transcript, tagged as a strength
    or weakness, with a reason and (for problems) a concrete suggestion."""
    quote: str = Field(min_length=1, max_length=400)
    kind: AnnotationKind
    reason: str
    suggestion: Optional[str] = None  # only meaningful when kind == "bad"
    category: Optional[AnnotationCategory] = None  # required when kind == "bad"


class PracticeFeedback(BaseModel):
    clarity: FeedbackDimension
    argument_strength: FeedbackDimension
    structure: FeedbackDimension
    annotations: list[TranscriptAnnotation] = []


class PracticeOut(BaseModel):
    id: int
    motion: Optional[str] = None
    side: Optional[Side] = None
    transcript: Optional[str] = None
    feedback: Optional[PracticeFeedback] = None
    created_at: Optional[str] = None
    # Relative URL for the original recording. Auth-checked, owner only.
    # Frontend fetches with the JWT and constructs a Blob URL for <audio>.
    audio_url: Optional[str] = None


CompetitionOut.model_rebuild()


# ---------- Rebuttal practice ----------
class ArgumentOut(BaseModel):
    id: int
    debate_id: int
    side: Side
    text: str
    topic: Optional[str] = None
    competition: Optional[str] = None


class RebuttalFeedback(BaseModel):
    relevance: FeedbackDimension
    argument_strength: FeedbackDimension
    structure: FeedbackDimension
    summary: Optional[str] = None
    annotations: list[TranscriptAnnotation] = []


class RebuttalOut(BaseModel):
    id: int
    argument: ArgumentOut
    transcript: Optional[str] = None
    feedback: Optional[RebuttalFeedback] = None
    duration_seconds: Optional[int] = None
    created_at: Optional[str] = None
    audio_url: Optional[str] = None


# ---------- Writing / documents ----------
SharePermission = Literal["view", "edit"]


class DocumentSummary(BaseModel):
    id: int
    title: str
    updated_at: str
    is_owner: bool
    has_share: bool
    is_demo: bool = False


class AuthorshipRun(BaseModel):
    """One run of consecutive characters attributed to the same author."""
    a: str  # author email
    n: int  # char count


class DocumentOut(BaseModel):
    id: int
    title: str
    content: str
    is_owner: bool
    can_edit: bool
    is_demo: bool = False
    share_token: Optional[str] = None
    share_permission: Optional[SharePermission] = None
    version: int
    updated_at: str
    # NULL when the document is imported from a .md file or pre-dates the
    # feature; the frontend hides the authorship overlay in that case.
    authorship: Optional[list[AuthorshipRun]] = None


class DocumentCreate(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    content: Optional[str] = None


class DocumentUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    content: Optional[str] = None


class ShareRequest(BaseModel):
    permission: SharePermission


class CollaboratorOut(BaseModel):
    user_id: int
    email: str
    handle: str  # local-part of email, used for @mentions
    is_owner: bool


class DocumentTaskCreate(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    assignee_email: Optional[str] = None
    assignee_label: Optional[str] = None  # 'all' for everyone
    deadline: Optional[datetime] = None


class DocumentTaskUpdate(BaseModel):
    completed: Optional[bool] = None
    description: Optional[str] = Field(default=None, min_length=1, max_length=500)
    deadline: Optional[datetime] = None
    assignee_email: Optional[str] = None
    assignee_label: Optional[str] = None


class DocumentTaskOut(BaseModel):
    id: int
    document_id: int
    document_title: Optional[str] = None
    creator_id: int
    creator_email: Optional[str] = None
    assignee_email: Optional[str] = None
    assignee_label: Optional[str] = None
    description: str
    deadline: Optional[datetime] = None
    completed: bool
    created_at: Optional[str] = None


# ---------- Writing AI ----------
class TextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


class SummaryResponse(BaseModel):
    summary: str


class OrganizeResponse(BaseModel):
    organized: str


class EvaluateRequest(BaseModel):
    content: str = Field(min_length=1, max_length=30000)


class EvaluateIssue(BaseModel):
    original: str
    issue: str
    suggestion: str
    category: Optional[str] = None  # '冗余' / '模糊' / '过长' / 其它


class EvaluateResponse(BaseModel):
    issues: list[EvaluateIssue]


EvidenceMode = Literal["keyword", "llm", "evidence"]


class EvidenceSearchRequest(BaseModel):
    mode: EvidenceMode
    query: str = Field(min_length=1, max_length=500)


class EvidenceResult(BaseModel):
    title: str
    snippet: str
    url: Optional[str] = None
    debate_id: Optional[int] = None


class EvidenceSearchResponse(BaseModel):
    mode: EvidenceMode
    results: list[EvidenceResult]


class RebutRequest(BaseModel):
    argument: str = Field(min_length=1, max_length=8000)


class RebutIssue(BaseModel):
    point: str
    problem: str


class RebutResponse(BaseModel):
    issues: list[RebutIssue]


class CounterArgumentsRequest(BaseModel):
    motion: str = Field(min_length=1, max_length=500)
    side: Side


class CounterArgument(BaseModel):
    title: str
    points: list[str]


class CounterArgumentsResponse(BaseModel):
    opposing_side: Side
    arguments: list[CounterArgument]
