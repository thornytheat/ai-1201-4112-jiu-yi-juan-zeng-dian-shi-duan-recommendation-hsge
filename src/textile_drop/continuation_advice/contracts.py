from dataclasses import dataclass, field

STAY = 'continue-to-origin'
SWITCH = 'switch-to-alternate'
NONE = 'no-usable-continuation'


@dataclass(frozen=True)
class ContinuationPlan:
    """How a follow-up receipt should proceed after a resident has already set out."""

    decision: str
    origin: str | None = None
    alternate: str | None = None
    origin_row_version: int | None = None
    alternate_row_version: int | None = None
    reason: str | None = None
    origin_remaining_minutes: float | None = None
    alternate_remaining_minutes: float | None = None
    detour_minutes: float | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self):
        body = {'decision': self.decision}
        if self.origin is not None:
            body['origin'] = self.origin
        if self.alternate is not None:
            body['alternate'] = self.alternate
        if self.origin_row_version is not None:
            body['origin_row_version'] = self.origin_row_version
        if self.alternate_row_version is not None:
            body['alternate_row_version'] = self.alternate_row_version
        if self.reason is not None:
            body['reason'] = self.reason
        if self.origin_remaining_minutes is not None:
            body['origin_remaining_minutes'] = self.origin_remaining_minutes
        if self.alternate_remaining_minutes is not None:
            body['alternate_remaining_minutes'] = self.alternate_remaining_minutes
        if self.detour_minutes is not None:
            body['detour_minutes'] = self.detour_minutes
        if self.notes:
            body['notes'] = list(self.notes)
        return body
