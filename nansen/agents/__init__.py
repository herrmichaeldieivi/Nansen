"""Agent registry — all 28 named agents from the report.

Atomic table (§2): 28 agents. Orchestrator (§3): CaseManagerAgent.
Total implemented here: 29 classes (the report's '27' was a miscount —
the atomic tables on pp.5-8 list 28 incl. Privacy/GDPRAgent).

Grouped into modules by journey phase for maintainability; each agent is
an independent class and can be split into its own microservice.
"""
from .pre_application import (
    QualificationAgent, ProgrammeDiscoveryAgent, LanguageAgent, AdmissionRouteAgent,
)
from .documents import (
    DocumentVaultAgent, TranslatorAgent, DocumentQCAgent, VPDPreparationAgent,
)
from .application import (
    UniAssistAgent, UniversityPortalAgent, DeadlineManagerAgent, PaymentAgent, TrackingAgent,
)
from .pre_arrival import (
    VisaAgent, ConsularRoutingAgent, FinanceAgent, InsuranceAgent, HousingAgent, TravelAgent,
)
from .arrival import (
    AnmeldungAgent, ResidencePermitAgent, EnrolmentAgent,
    CourseRegistrationAgent, OrientationAgent, StudentServicesAgent,
)
from .platform import (
    MonitoringAgent, EscalationAgent, PrivacyGDPRAgent, CaseManagerAgent,
)
from .outreach import OutreachAgent

REGISTRY = {
    "QualificationAgent": QualificationAgent,
    "ProgrammeDiscoveryAgent": ProgrammeDiscoveryAgent,
    "LanguageAgent": LanguageAgent,
    "DocumentVaultAgent": DocumentVaultAgent,
    "TranslatorAgent": TranslatorAgent,
    "DocumentQCAgent": DocumentQCAgent,
    "AdmissionRouteAgent": AdmissionRouteAgent,
    "VPDPreparationAgent": VPDPreparationAgent,
    "UniAssistAgent": UniAssistAgent,
    "UniversityPortalAgent": UniversityPortalAgent,
    "DeadlineManagerAgent": DeadlineManagerAgent,
    "PaymentAgent": PaymentAgent,
    "TrackingAgent": TrackingAgent,
    "VisaAgent": VisaAgent,
    "ConsularRoutingAgent": ConsularRoutingAgent,
    "FinanceAgent": FinanceAgent,
    "InsuranceAgent": InsuranceAgent,
    "HousingAgent": HousingAgent,
    "TravelAgent": TravelAgent,
    "AnmeldungAgent": AnmeldungAgent,
    "ResidencePermitAgent": ResidencePermitAgent,
    "EnrolmentAgent": EnrolmentAgent,
    "CourseRegistrationAgent": CourseRegistrationAgent,
    "OrientationAgent": OrientationAgent,
    "StudentServicesAgent": StudentServicesAgent,
    "MonitoringAgent": MonitoringAgent,
    "EscalationAgent": EscalationAgent,
    "PrivacyGDPRAgent": PrivacyGDPRAgent,
    "CaseManagerAgent": CaseManagerAgent,
    "OutreachAgent": OutreachAgent,
}

__all__ = list(REGISTRY.keys()) + ["REGISTRY"]
