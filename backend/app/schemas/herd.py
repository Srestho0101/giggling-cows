from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import List, Literal, Optional
import uuid
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import AuditBase


def _dhaka_today() -> date:
    return datetime.now(ZoneInfo("Asia/Dhaka")).date()


# WAREHOUSE
class WarehouseBase(BaseModel):
    name: str = Field(..., max_length=100)
    name_bn: Optional[str] = Field(None, max_length=100)
    housing_type: str = Field("shed", max_length=50)
    capacity: int = Field(10, ge=1)


class WarehouseCreate(WarehouseBase):
    pass


class WarehouseUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    name_bn: Optional[str] = Field(None, max_length=100)
    housing_type: Optional[str] = Field(None, max_length=50)
    capacity: Optional[int] = Field(None, ge=1)
    is_archived: Optional[bool] = None


class WarehouseRead(WarehouseBase, AuditBase):
    warehouse_id: uuid.UUID
    is_archived: bool
    current_occupancy: Optional[int] = 0


# SUPPLIER
class SupplierBase(BaseModel):
    name: str = Field(..., max_length=150)
    phone: Optional[str] = Field(None, max_length=50)
    supplier_type: str = Field("individual", max_length=50)


class SupplierCreate(SupplierBase):
    pass


class SupplierUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=150)
    phone: Optional[str] = Field(None, max_length=50)
    supplier_type: Optional[str] = Field(None, max_length=50)
    is_archived: Optional[bool] = None


class SupplierRead(SupplierBase, AuditBase):
    supplier_id: uuid.UUID
    is_archived: bool


# WEIGHT RECORD
class WeightRecordBase(BaseModel):
    weigh_date: date
    weight_kg: Decimal = Field(..., gt=0, max_digits=8, decimal_places=2)
    source: str = Field("estimate", pattern="^(scale|tape|estimate)$")
    notes: Optional[str] = None


class WeightRecordCreate(WeightRecordBase):
    @model_validator(mode="after")
    def validate_weigh_date_not_future(self) -> "WeightRecordCreate":
        if self.weigh_date > _dhaka_today():
            raise ValueError("Weigh date cannot be in the future.")
        return self


class WeightRecordUpdate(BaseModel):
    weigh_date: Optional[date] = None
    weight_kg: Optional[Decimal] = Field(None, gt=0, max_digits=8, decimal_places=2)
    source: Optional[str] = Field(None, pattern="^(scale|tape|estimate)$")
    notes: Optional[str] = None
    is_archived: Optional[bool] = None

    @model_validator(mode="after")
    def validate_weigh_date_not_future(self) -> "WeightRecordUpdate":
        if self.weigh_date is not None and self.weigh_date > _dhaka_today():
            raise ValueError("Weigh date cannot be in the future.")
        return self


class WeightRecordRead(WeightRecordBase, AuditBase):
    weight_id: uuid.UUID
    cow_id: uuid.UUID
    is_archived: bool = False


# COW WAREHOUSE MOVEMENT HISTORY
class CowWarehouseHistoryCreate(BaseModel):
    warehouse_id: uuid.UUID
    moved_in_date: date
    reason: Optional[str] = Field(None, max_length=200)


class CowWarehouseHistoryRead(AuditBase):
    movement_id: uuid.UUID
    cow_id: uuid.UUID
    warehouse_id: uuid.UUID
    warehouse_name: Optional[str] = None
    moved_in_date: date
    moved_out_date: Optional[date] = None
    reason: Optional[str] = None


# COW
CANONICAL_COW_CATEGORIES = ("dairy", "beef", "duel-purpose")
FEMALE_COW_TYPES = {
    "cow": "Cow",
    "heifer": "Heifer",
    "heifer calf": "Heifer Calf",
}
MALE_COW_TYPES = {
    "bull": "Bull",
    "bull calf": "Bull Calf",
    "ox": "Ox",
}


def normalize_cow_category(category: str) -> str:
    cleaned = category.strip().lower()
    if cleaned in ("dairy", "milking cow", "gaavi", "heifer", "heifer calf", "cow", "calf"):
        return "dairy"
    if cleaned in ("beef", "bull", "bull calf", "ox"):
        return "beef"
    if cleaned in ("dual-purpose", "dual purpose", "duel-purpose"):
        return "duel-purpose"
    raise ValueError("Category must be one of: dairy, beef, duel-purpose.")


def validate_sex_and_cow_type(sex: str, cow_type: Optional[str]) -> Optional[str]:
    if cow_type is None:
        return None
    cleaned = cow_type.strip()
    if not cleaned:
        return None
    key = cleaned.lower()
    if sex == "female":
        if key in FEMALE_COW_TYPES:
            return FEMALE_COW_TYPES[key]
        if key in MALE_COW_TYPES:
            raise ValueError("Female cows cannot have a male cow type (Bull, Bull Calf, Ox).")
        raise ValueError("Invalid cow type for female cow. Choose Cow, Heifer, or Heifer Calf.")
    if sex == "male":
        if key in MALE_COW_TYPES:
            return MALE_COW_TYPES[key]
        if key in FEMALE_COW_TYPES:
            raise ValueError("Male cows cannot have a female cow type (Cow, Heifer, Heifer Calf).")
        raise ValueError("Invalid cow type for male cow. Choose Bull, Bull Calf, or Ox.")
    return cleaned


class CowBase(BaseModel):
    current_tag_number: str = Field(..., max_length=50)
    sex: str = Field(..., pattern="^(male|female)$")
    category: str = Field(..., max_length=50)  # dairy, beef, duel-purpose
    cow_type: Optional[str] = Field(None, max_length=50)
    breed: Optional[str] = Field(None, pattern="^(deshi|friesian|other)$")
    color: Optional[str] = Field(None, max_length=80)
    marking: Optional[str] = Field(None, max_length=200)
    profile_picture_url: Optional[str] = None
    birth_date: Optional[date] = None
    acquisition_type: str = Field(..., pattern="^(born_on_farm|bought_from_supplier|bought_from_bazar)$")
    acquisition_date: date
    purchase_price: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2)
    supplier_id: Optional[uuid.UUID] = None
    dam_id: Optional[uuid.UUID] = None
    sire_id: Optional[uuid.UUID] = None
    sire_registry_id: Optional[uuid.UUID] = None
    origin_calving_id: Optional[uuid.UUID] = None
    birth_weight_kg: Optional[Decimal] = Field(None, gt=0, max_digits=8, decimal_places=2)
    initial_weight_kg: Optional[Decimal] = Field(None, gt=0, max_digits=8, decimal_places=2)
    initial_weight_source: str = Field("estimate", pattern="^(scale|tape|estimate)$")
    weight_group_id: Optional[uuid.UUID] = None
    weight_source: Optional[str] = Field(None, pattern="^(scale|tape|estimate)$")
    warehouse_id: uuid.UUID
    status: str = Field("active", pattern="^(active|sold|deceased|archived)$")
    gives_milk: Optional[bool] = None
    milking_sessions: Optional[List[Literal["morning", "noon", "evening"]]] = None
    sold_date: Optional[date] = None
    sale_price: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2)
    buyer_name: Optional[str] = Field(None, max_length=150)
    buyer_phone: Optional[str] = Field(None, max_length=50)
    buyer_address: Optional[str] = Field(None, max_length=255)
    sale_notes: Optional[str] = None
    notes: Optional[str] = None


class CowCreate(CowBase):
    @model_validator(mode="after")
    def validate_acquisition_rules(self) -> "CowCreate":
        self.category = normalize_cow_category(self.category)
        self.cow_type = validate_sex_and_cow_type(self.sex, self.cow_type)
        if self.acquisition_type == "born_on_farm":
            if self.supplier_id is not None:
                raise ValueError("Born on farm cows cannot have a supplier_id.")
            # Born-on-farm cows must not carry a purchase price
            self.purchase_price = Decimal("0")
            if self.birth_date is not None:
                self.acquisition_date = self.birth_date
        # Acquisition date must not precede birth date
        if self.birth_date is not None and self.acquisition_date < self.birth_date:
            raise ValueError("Acquisition date cannot be earlier than birth date.")
        if self.sex == "male" or self.status != "active":
            self.gives_milk = False
            self.milking_sessions = []
        else:
            if self.gives_milk is None:
                self.gives_milk = (self.cow_type or "").strip().lower() == "cow"
            if self.gives_milk:
                if not self.milking_sessions:
                    self.milking_sessions = ["morning", "noon", "evening"]
            else:
                self.milking_sessions = []
        return self


class CowUpdate(BaseModel):
    weight_group_id: Optional[uuid.UUID] = None
    weight_source: Optional[str] = Field(None, pattern="^(scale|tape|estimate)$")
    current_tag_number: Optional[str] = Field(None, max_length=50)
    sex: Optional[str] = Field(None, pattern="^(male|female)$")
    category: Optional[str] = Field(None, max_length=50)
    cow_type: Optional[str] = Field(None, max_length=50)
    breed: Optional[str] = Field(None, pattern="^(deshi|friesian|other)$")
    color: Optional[str] = Field(None, max_length=80)
    marking: Optional[str] = Field(None, max_length=200)
    profile_picture_url: Optional[str] = None
    birth_date: Optional[date] = None
    acquisition_type: Optional[str] = Field(None, pattern="^(born_on_farm|bought_from_supplier|bought_from_bazar)$")
    acquisition_date: Optional[date] = None
    purchase_price: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2)
    supplier_id: Optional[uuid.UUID] = None
    dam_id: Optional[uuid.UUID] = None
    sire_id: Optional[uuid.UUID] = None
    sire_registry_id: Optional[uuid.UUID] = None
    birth_weight_kg: Optional[Decimal] = Field(None, gt=0, max_digits=8, decimal_places=2)
    warehouse_id: Optional[uuid.UUID] = None
    status: Optional[str] = Field(None, pattern="^(active|sold|deceased|archived)$")
    gives_milk: Optional[bool] = None
    milking_sessions: Optional[List[Literal["morning", "noon", "evening"]]] = None
    sold_date: Optional[date] = None
    sale_price: Optional[Decimal] = Field(None, ge=0, max_digits=12, decimal_places=2)
    buyer_name: Optional[str] = Field(None, max_length=150)
    buyer_phone: Optional[str] = Field(None, max_length=50)
    buyer_address: Optional[str] = Field(None, max_length=255)
    sale_notes: Optional[str] = None
    notes: Optional[str] = None
    is_archived: Optional[bool] = None


class CowRead(CowBase, AuditBase):
    cow_id: uuid.UUID
    is_archived: bool
    gives_milk: bool = False
    milking_sessions: List[Literal["morning", "noon", "evening"]] = Field(default_factory=list)
    warehouse_name: Optional[str] = None
    supplier_name: Optional[str] = None
    dam_tag: Optional[str] = None
    sire_tag: Optional[str] = None
    age: Optional[str] = None
    age_group: Optional[str] = None
    latest_weight_kg: Optional[Decimal] = None
    latest_weight_date: Optional[date] = None
    latest_weight_source: Optional[str] = None
    weight_is_stale: bool = False
    needs_reweigh_prompt: bool = False
    reweigh_prompt_reason: Optional[str] = None
    weight_group_id: Optional[uuid.UUID] = None
    weight_group_name_en: Optional[str] = None
    weight_group_name_bn: Optional[str] = None
    weight_group_sort_order: Optional[int] = None
    days_on_farm: Optional[int] = None

    @model_validator(mode="after")
    def calculate_derived_fields(self) -> "CowRead":
        today = _dhaka_today()
        if self.acquisition_date:
            self.days_on_farm = max(0, (today - self.acquisition_date).days)
        else:
            self.days_on_farm = None

        category = self.category.strip().casefold()
        if "dairy" in category or "milk" in category:
            self.age = None
            self.age_group = None
            return self

        if self.birth_date is None or self.birth_date > today:
            self.age = None
            self.age_group = None
            return self

        months = (today.year - self.birth_date.year) * 12 + today.month - self.birth_date.month
        if today.day < self.birth_date.day:
            months -= 1
        months = max(months, 0)
        years, remaining_months = divmod(months, 12)
        age_parts = []
        if years:
            age_parts.append(f"{years} {'year' if years == 1 else 'years'}")
        if remaining_months or not years:
            age_parts.append(f"{remaining_months} {'month' if remaining_months == 1 else 'months'}")
        self.age = ", ".join(age_parts)
        if today < _add_months(self.birth_date, 4):
            if self.breed == "deshi":
                self.age_group = "Deshi Calf"
            elif self.breed == "friesian":
                self.age_group = "Friesian Calf"
            else:
                self.age_group = "Calf"
        elif today <= _add_months(self.birth_date, 10):
            self.age_group = "Medium"
        else:
            self.age_group = "Adult"
        return self


class CowWeightGroupBase(BaseModel):
    name_en: str = Field(..., min_length=1, max_length=100)
    name_bn: str = Field(..., min_length=1, max_length=100)
    min_kg: Decimal = Field(..., ge=0, max_digits=8, decimal_places=2)
    max_kg: Optional[Decimal] = Field(None, gt=0, max_digits=8, decimal_places=2)
    sort_order: int = Field(..., ge=1)
    is_active: bool = True

    @model_validator(mode="after")
    def validate_bounds(self) -> "CowWeightGroupBase":
        if self.max_kg is not None and self.max_kg <= self.min_kg:
            raise ValueError("max_kg must be greater than min_kg.")
        return self


class CowWeightGroupCreate(CowWeightGroupBase):
    pass


class CowWeightGroupUpdate(BaseModel):
    name_en: Optional[str] = Field(None, min_length=1, max_length=100)
    name_bn: Optional[str] = Field(None, min_length=1, max_length=100)
    min_kg: Optional[Decimal] = Field(None, ge=0, max_digits=8, decimal_places=2)
    max_kg: Optional[Decimal] = Field(None, gt=0, max_digits=8, decimal_places=2)
    sort_order: Optional[int] = Field(None, ge=1)
    is_active: Optional[bool] = None
    is_archived: Optional[bool] = None


class CowWeightGroupRead(AuditBase):
    weight_group_id: uuid.UUID
    name_en: str
    name_bn: str
    min_kg: Decimal
    max_kg: Optional[Decimal] = None
    sort_order: int
    is_active: bool = True
    is_archived: bool = False
    model_config = ConfigDict(from_attributes=True)


class CowFeedAllocationRead(BaseModel):
    allocation_id: uuid.UUID
    feeding_log_id: Optional[uuid.UUID] = None
    feeding_log_item_id: uuid.UUID
    feed_type_id: Optional[uuid.UUID] = None
    feed_name: Optional[str] = None
    feed_name_bn: Optional[str] = None
    feeding_date: Optional[date] = None
    shift: Optional[str] = None
    weight_group_snapshot: uuid.UUID
    weight_group_name_en: Optional[str] = None
    weight_group_name_bn: Optional[str] = None
    cow_weight_snapshot: Optional[Decimal] = None
    allocated_kg: Decimal
    unit_cost_snapshot: Decimal
    allocated_cost: Decimal
    cost_source: str = "stock"
    is_estimated: bool = True


def _add_months(value: date, months: int) -> date:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)


class CowOffspringRead(BaseModel):
    cow_id: uuid.UUID
    current_tag_number: str
    sex: str
    category: str
    cow_type: Optional[str] = None
    birth_date: Optional[date] = None
    status: str
    other_parent_id: Optional[uuid.UUID] = None
    other_parent_tag: Optional[str] = None
    conception_method: Optional[str] = None
    birth_weight_kg: Optional[Decimal] = None

    model_config = ConfigDict(from_attributes=True)


class CowPedigreeNode(BaseModel):
    cow_id: Optional[uuid.UUID] = None
    sire_registry_id: Optional[uuid.UUID] = None
    label: str
    is_external: bool = False


class CowPedigreeRead(BaseModel):
    dam: Optional[CowPedigreeNode] = None
    sire: Optional[CowPedigreeNode] = None
    maternal_grand_dam: Optional[CowPedigreeNode] = None
    maternal_grand_sire: Optional[CowPedigreeNode] = None
    paternal_grand_dam: Optional[CowPedigreeNode] = None
    paternal_grand_sire: Optional[CowPedigreeNode] = None
    related_sire_ids: List[uuid.UUID] = Field(default_factory=list)
    related_sire_cow_ids: List[uuid.UUID] = Field(default_factory=list)


class CowOriginContextRead(BaseModel):
    calving_id: uuid.UUID
    pregnancy_id: uuid.UUID
    breeding_id: Optional[uuid.UUID] = None
    dam_id: uuid.UUID
    dam_tag: Optional[str] = None
    sire_display_name: Optional[str] = None
    conception_method: Optional[str] = None
    insemination_date: Optional[date] = None
    calving_date: date
    gestation_days: Optional[int] = None
    calving_ease: str
    birth_weight_kg: Optional[Decimal] = None
    littermates: List[CowOffspringRead] = Field(default_factory=list)


class CowReproductiveSummaryRead(BaseModel):
    state: str = "open"  # open | bred | suspected_pregnant | pregnant | vwp
    days_pregnant: Optional[int] = None
    days_since_breeding: Optional[int] = None
    expected_calving_date: Optional[date] = None
    dry_off_date: Optional[date] = None
    next_breeding_eligible_date: Optional[date] = None
    active_pregnancy_id: Optional[uuid.UUID] = None
    latest_open_breeding_id: Optional[uuid.UUID] = None


class CowSaleRecordRead(BaseModel):
    sale_date: Optional[date] = None
    sale_price: Optional[Decimal] = None
    buyer_name: Optional[str] = None
    buyer_phone: Optional[str] = None
    buyer_address: Optional[str] = None
    buyer_type: Optional[str] = None
    customer_id: Optional[uuid.UUID] = None
    invoice_id: Optional[uuid.UUID] = None
    invoice_number: Optional[str] = None
    invoice_status: Optional[str] = None
    paid_amount: Optional[Decimal] = None
    outstanding_balance: Optional[Decimal] = None
    notes: Optional[str] = None


class CowDetailRead(CowRead):
    sire_display_name: Optional[str] = None
    warehouse_history: List[CowWarehouseHistoryRead] = []
    weight_records: List[WeightRecordRead] = []
    offspring: List[CowOffspringRead] = []
    sale_record: Optional[CowSaleRecordRead] = None
    origin_context: Optional[CowOriginContextRead] = None
    pedigree: Optional[CowPedigreeRead] = None
    reproductive_summary: Optional[CowReproductiveSummaryRead] = None
    estimated_feed_cost_total: Decimal = Decimal("0.00")
    estimated_feed_cost_30d: Decimal = Decimal("0.00")
    estimated_feed_cost_today: Decimal = Decimal("0.00")
    estimated_feed_cost_daily_avg: Decimal = Decimal("0.00")
    feed_cost_is_estimated: bool = True
    feed_allocations: List[CowFeedAllocationRead] = []
