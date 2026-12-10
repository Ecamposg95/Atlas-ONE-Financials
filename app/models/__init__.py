"""Modelos SQLAlchemy de Atlas Financials.

Importar aquí cada módulo de modelos: Base.metadata solo conoce las tablas
cuyos módulos fueron importados (crítico para create_all en tests y para
autogenerate de Alembic).
"""

from app.models.accounting import Account, JournalEntry, JournalEntryLine  # noqa: F401
from app.models.agent import AgentActionLog, AgentKey, AgentProposal  # noqa: F401
from app.models.attachment import Attachment, AttachmentBlob  # noqa: F401
from app.models.bank_reconciliation import BankMatch, BankStatement, BankStatementLine  # noqa: F401
from app.models.assistant import AiUsage, AssistantAction, AssistantConversation, AssistantMessage  # noqa: F401
from app.models.business_unit import BusinessUnit  # noqa: F401
from app.models.cash_cut import CashCut  # noqa: F401
from app.models.category import Category  # noqa: F401
from app.models.change_log import ChangeLog  # noqa: F401
from app.models.contact import Customer, Vendor  # noqa: F401
from app.models.expense import Expense, ExpenseLine  # noqa: F401
from app.models.financial_account import FinancialAccount  # noqa: F401
from app.models.fiscal_document import (  # noqa: F401
    FiscalDocument,
    FiscalDocumentConcept,
    FiscalDocumentConceptTax,
    FiscalDocumentXml,
    FiscalSeries,
    FiscalSignatureLog,
)
from app.models.fiscal_entity import FiscalEntity  # noqa: F401
from app.models.fiscal_year import FiscalYearLock  # noqa: F401
from app.models.fixed_asset import FixedAsset  # noqa: F401
from app.models.historical import HistoricalLoad, HistoricalPoint  # noqa: F401
from app.models.import_batch import ImportBatch, ImportRow  # noqa: F401
from app.models.income import Income  # noqa: F401
from app.models.loan import Loan, LoanInsuranceAccrual, LoanPayment  # noqa: F401
from app.models.organization import Organization, OrganizationMember  # noqa: F401
from app.models.payable import Payable  # noqa: F401
from app.models.period import PeriodLock  # noqa: F401
from app.models.project import Project  # noqa: F401
from app.models.receivable import Receivable  # noqa: F401
from app.models.recurring import RecurringRule  # noqa: F401
from app.models.settlement import ProcessorCutoffClose, ProcessorSettlement  # noqa: F401
from app.models.transaction import FinancialTransaction  # noqa: F401
from app.models.user import User  # noqa: F401

