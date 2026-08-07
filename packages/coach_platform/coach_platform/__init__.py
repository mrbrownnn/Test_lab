"""Platform layer: persistence, limits, identity, queue.

Everything the domain core deliberately does not know about. The dependency runs
one way — ``coach_platform`` imports ``coach_core``, never the reverse — which is
what keeps the reasoning layer testable with no database, no Redis and no
network.
"""

from .auth import AuthError, Principal, StaticVerifier, TokenVerifier
from .events import EventBus, LiveEvent
from .limits import BudgetDecision, Limiter, RateDecision
from .models import (
    AuditLog,
    Base,
    Message,
    Session,
    Turn,
    TurnEvent,
    TurnStatus,
    UsageLedger,
    User,
)
from .queue import Delivery, MemoryQueue, TurnJob, TurnQueue, build_queue
from .repository import (
    AuditRepository,
    SessionRepository,
    TurnRepository,
    UsageRepository,
    UserRepository,
)

__all__ = [
    "AuditLog",
    "AuditRepository",
    "AuthError",
    "Base",
    "BudgetDecision",
    "Delivery",
    "EventBus",
    "Limiter",
    "LiveEvent",
    "MemoryQueue",
    "Message",
    "Principal",
    "RateDecision",
    "Session",
    "SessionRepository",
    "StaticVerifier",
    "TokenVerifier",
    "Turn",
    "TurnEvent",
    "TurnJob",
    "TurnQueue",
    "TurnRepository",
    "TurnStatus",
    "UsageLedger",
    "UsageRepository",
    "User",
    "UserRepository",
    "build_queue",
]
