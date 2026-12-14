from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import List
import uuid
from zoneinfo import ZoneInfo
from sqlalchemy import exists, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.health import BreedingRecord, HealthRecord, Pregnancy, PregnancyReport
from app.models.evaluation import PurchaseEvaluation
from app.models.feeding import Expense, FeedStockEntry, FeedingLog, FeedingLogItem, FeedingRecord
from app.models.herd import Cow, Warehouse
from app.models.labor import MillCharge, SalaryPayment
from app.models.sales import MilkProduction, SalePayment, SalesInvoice, SalesInvoiceLine
from app.schemas.reports import DashboardAlertItem, DashboardOverviewResponse, ProfitabilityReport


async def get_dashboard_overview(session: AsyncSession) -> DashboardOverviewResponse:
    today = datetime.now(ZoneInfo("Asia/Dhaka")).date()
    week_ago = today - timedelta(days=7)
    month_ago = today - timedelta(days=30)
    month_start = today.replace(day=1)

    # 1. Consolidated scalar metrics in a single round-trip query
    scalars_stmt = select(
        # Cow stats
        select(func.count(Cow.cow_id))
        .where(Cow.is_archived == False)
        .scalar_subquery()
        .label("total_cows"),
        select(func.count(Cow.cow_id))
        .where(Cow.is_archived == False, Cow.status == "active")
        .scalar_subquery()
        .label("active_cows"),
        select(func.count(Cow.cow_id))
        .where(Cow.is_archived == False, Cow.status == "sold")
        .scalar_subquery()
        .label("sold_cows"),
        select(func.count(Cow.cow_id))
        .where(Cow.is_archived == False, Cow.status == "deceased")
        .scalar_subquery()
        .label("deceased_cows"),
        # Milk stats
        select(func.coalesce(func.sum(MilkProduction.liters), 0))
        .where(
            MilkProduction.production_date == today,
            MilkProduction.is_archived == False,
            MilkProduction.is_void == False,
        )
        .scalar_subquery()
        .label("milk_today"),
        select(func.coalesce(func.sum(MilkProduction.liters), 0))
        .where(
            MilkProduction.production_date >= week_ago,
            MilkProduction.is_archived == False,
            MilkProduction.is_void == False,
        )
        .scalar_subquery()
        .label("milk_week"),
        select(func.coalesce(func.sum(MilkProduction.liters), 0))
        .where(
            MilkProduction.production_date >= month_start,
            MilkProduction.is_archived == False,
            MilkProduction.is_void == False,
        )
        .scalar_subquery()
        .label("milk_month"),
        # Monthly Financials
        select(func.coalesce(func.sum(SalesInvoice.total_amount), 0))
        .where(
            SalesInvoice.invoice_date >= month_start,
            SalesInvoice.status.in_(["issued", "partially_paid", "paid"]),
        )
        .scalar_subquery()
        .label("month_inv"),
        select(func.coalesce(func.sum(SalePayment.amount), 0))
        .where(
            SalePayment.payment_date >= month_start,
            SalePayment.status == "paid",
        )
        .scalar_subquery()
        .label("month_cash"),
        select(
            func.coalesce(
                func.sum(SalesInvoice.total_amount - SalesInvoice.paid_amount), 0
            )
        )
        .where(SalesInvoice.status.in_(["issued", "partially_paid"]))
        .scalar_subquery()
        .label("total_receivables"),
        # Monthly Expenses
        select(func.coalesce(func.sum(FeedingRecord.cost), 0))
        .where(
            FeedingRecord.feeding_date >= month_start,
            FeedingRecord.is_archived == False,
        )
        .scalar_subquery()
        .label("feed_exp"),
        select(func.coalesce(func.sum(Expense.amount), 0))
        .where(
            Expense.expense_date >= month_start,
            Expense.is_archived == False,
            Expense.is_void == False,
        )
        .scalar_subquery()
        .label("gen_exp"),
        select(func.coalesce(func.sum(HealthRecord.cost), 0))
        .where(
            HealthRecord.record_date >= month_start,
            HealthRecord.is_archived == False,
        )
        .scalar_subquery()
        .label("health_exp"),
        select(func.coalesce(func.sum(SalaryPayment.net_paid), 0))
        .where(
            SalaryPayment.paid_date >= month_start,
            SalaryPayment.status == "paid",
        )
        .scalar_subquery()
        .label("salary_exp"),
        select(func.coalesce(func.sum(MillCharge.amount), 0))
        .where(
            MillCharge.charge_date >= month_start,
            MillCharge.is_archived == False,
            MillCharge.is_void == False,
        )
        .scalar_subquery()
        .label("mill_exp"),
    )
    scalars = (await session.execute(scalars_stmt)).first()
    daily_log_feed_exp = Decimal(str((await session.execute(
        select(func.coalesce(func.sum(FeedingLogItem.total_cost), 0))
        .join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id)
        .where(FeedingLog.feeding_date >= month_start, FeedingLog.feeding_date <= today)
    )).scalar_one() or 0))

    total_cows = scalars.total_cows or 0
    active_cows = scalars.active_cows or 0
    sold_cows = scalars.sold_cows or 0
    deceased_cows = scalars.deceased_cows or 0
    milk_today = Decimal(str(scalars.milk_today or 0))
    milk_week = Decimal(str(scalars.milk_week or 0))
    milk_month = Decimal(str(scalars.milk_month or 0))
    month_inv = Decimal(str(scalars.month_inv or 0))
    month_cash = Decimal(str(scalars.month_cash or 0))
    total_receivables = Decimal(str(scalars.total_receivables or 0))
    feed_exp = Decimal(str(scalars.feed_exp or 0)) + daily_log_feed_exp
    gen_exp = Decimal(str(scalars.gen_exp or 0))
    health_exp = Decimal(str(scalars.health_exp or 0))
    salary_exp = Decimal(str(scalars.salary_exp or 0))
    mill_exp = Decimal(str(scalars.mill_exp or 0))
    month_expenses = feed_exp + gen_exp + health_exp + salary_exp + mill_exp

    # 2. Active cow breakdown by category and warehouse in a single query
    active_cows_stmt = (
        select(Cow.category, Warehouse.name)
        .outerjoin(Warehouse, Cow.warehouse_id == Warehouse.warehouse_id)
        .where(Cow.is_archived == False, Cow.status == "active")
    )
    active_rows = (await session.execute(active_cows_stmt)).all()
    cows_by_category = {}
    cows_by_warehouse = {}
    for cat, wh_name in active_rows:
        if cat:
            cows_by_category[cat] = cows_by_category.get(cat, 0) + 1
        if wh_name:
            cows_by_warehouse[wh_name] = cows_by_warehouse.get(wh_name, 0) + 1

    # 3. Action Alerts
    alerts: List[DashboardAlertItem] = []

    # Health items due or overdue within next 7 days
    health_alerts_stmt = (
        select(HealthRecord, Cow.current_tag_number)
        .join(Cow, HealthRecord.cow_id == Cow.cow_id)
        .where(
            HealthRecord.next_due_date.is_not(None),
            HealthRecord.next_due_date <= today + timedelta(days=7),
            HealthRecord.is_archived == False,
            Cow.status == "active",
            Cow.is_archived == False,
        )
        .order_by(HealthRecord.next_due_date.asc())
        .limit(10)
    )
    health_rows = (await session.execute(health_alerts_stmt)).all()
    for hr, tag in health_rows:
        overdue_days = max(0, (today - hr.next_due_date).days)
        alerts.append(
            DashboardAlertItem(
                id=hr.health_id,
                cow_tag=tag,
                item_type=f"{hr.record_type}_due",
                due_date=hr.next_due_date,
                days_overdue=overdue_days,
                description=f"{hr.record_type.capitalize()} scheduled for {tag} ({hr.details or 'Routine'})",
            )
        )

    # Upcoming calvings within next 14 days — prefer Pregnancy episodes, fall back to unlinked PregnancyReports
    ep_alerts_stmt = (
        select(Pregnancy, Cow.current_tag_number)
        .join(Cow, Pregnancy.cow_id == Cow.cow_id)
        .where(
            Pregnancy.status.in_(["confirmed", "suspected"]),
            Pregnancy.expected_calving_date.is_not(None),
            Pregnancy.expected_calving_date <= today + timedelta(days=14),
            Pregnancy.ended_at.is_(None),
            Pregnancy.is_archived == False,
            Cow.status == "active",
            Cow.is_archived == False,
        )
        .order_by(Pregnancy.expected_calving_date.asc())
        .limit(10)
    )
    ep_rows = (await session.execute(ep_alerts_stmt)).all()
    alerted_cow_ids = set()
    for ep, tag in ep_rows:
        overdue_days = max(0, (today - ep.expected_calving_date).days)
        alerted_cow_ids.add(ep.cow_id)
        alerts.append(
            DashboardAlertItem(
                id=ep.pregnancy_id,
                cow_tag=tag,
                item_type="expected_calving",
                due_date=ep.expected_calving_date,
                days_overdue=overdue_days,
                description=f"Expected Calving for {tag} (Status: {ep.status})",
            )
        )

    calved_sibling = PregnancyReport.__table__.alias("calved_sibling")
    has_subsequent_calving = exists(
        select(calved_sibling.c.pregnancy_id).where(
            calved_sibling.c.cow_id == PregnancyReport.cow_id,
            calved_sibling.c.is_archived == False,
            calved_sibling.c.report_date >= PregnancyReport.report_date,
            (
                (calved_sibling.c.actual_calving_date.is_not(None))
                | (calved_sibling.c.status.in_(["calved", "aborted", "failed"]))
            ),
        )
    )
    preg_alerts_stmt = (
        select(PregnancyReport, Cow.current_tag_number)
        .join(Cow, PregnancyReport.cow_id == Cow.cow_id)
        .where(
            PregnancyReport.episode_id.is_(None),
            PregnancyReport.status.in_(["confirmed", "suspected"]),
            PregnancyReport.expected_calving_date.is_not(None),
            PregnancyReport.expected_calving_date <= today + timedelta(days=14),
            PregnancyReport.actual_calving_date.is_(None),
            PregnancyReport.is_archived == False,
            Cow.status == "active",
            Cow.is_archived == False,
            ~has_subsequent_calving,
        )
        .order_by(PregnancyReport.expected_calving_date.asc())
        .limit(10)
    )
    preg_rows = (await session.execute(preg_alerts_stmt)).all()
    for pr, tag in preg_rows:
        if pr.cow_id in alerted_cow_ids:
            continue
        overdue_days = max(0, (today - pr.expected_calving_date).days)
        alerts.append(
            DashboardAlertItem(
                id=pr.pregnancy_id,
                cow_tag=tag,
                item_type="expected_calving",
                due_date=pr.expected_calving_date,
                days_overdue=overdue_days,
                description=f"Expected Calving for {tag} (Status: {pr.status})",
            )
        )

    # Split alert counts by domain for sidebar badge routing
    health_alert_count = sum(1 for a in alerts if a.item_type != "expected_calving")
    breeding_alert_count = sum(1 for a in alerts if a.item_type == "expected_calving")

    return DashboardOverviewResponse(
        total_cows=total_cows,
        active_cows=active_cows,
        sold_cows=sold_cows,
        deceased_cows=deceased_cows,
        cows_by_category=cows_by_category,
        cows_by_warehouse=cows_by_warehouse,
        milk_today_liters=milk_today,
        milk_this_week_liters=milk_week,
        milk_this_month_liters=milk_month,
        month_invoiced_revenue=month_inv,
        month_cash_collected=month_cash,
        month_total_expenses=month_expenses,
        total_unpaid_receivables=total_receivables,
        alerts=alerts,
        health_alert_count=health_alert_count,
        breeding_alert_count=breeding_alert_count,
    )


async def get_profitability_report(
    session: AsyncSession, start_date: date, end_date: date
) -> ProfitabilityReport:
    # 1. Invoiced revenue — use net invoice totals (after discount) instead of
    #    gross line_total sums so that revenue & receivables stay consistent
    #    with the dashboard (which sums SalesInvoice.total_amount).
    net_inv_stmt = (
        select(func.coalesce(func.sum(SalesInvoice.total_amount), 0))
        .where(
            SalesInvoice.invoice_date >= start_date,
            SalesInvoice.invoice_date <= end_date,
            SalesInvoice.status.in_(["issued", "partially_paid", "paid"]),
        )
    )
    total_invoiced = Decimal(str((await session.execute(net_inv_stmt)).scalar() or 0))

    # Receivables are a point-in-time outstanding balance, not revenue less
    # cash received within the selected profitability period. Keep this metric
    # consistent with the Today dashboard and invoice list.
    receivables_stmt = select(
        func.coalesce(func.sum(SalesInvoice.total_amount - SalesInvoice.paid_amount), 0)
    ).where(SalesInvoice.status.in_(["issued", "partially_paid"]))
    uncollected = Decimal(str((await session.execute(receivables_stmt)).scalar() or 0))

    # Per-type gross breakdown (for informational split only)
    lines_stmt = (
        select(SalesInvoiceLine.item_type, func.coalesce(func.sum(SalesInvoiceLine.line_total), 0))
        .join(SalesInvoice, SalesInvoiceLine.invoice_id == SalesInvoice.invoice_id)
        .where(
            SalesInvoice.invoice_date >= start_date,
            SalesInvoice.invoice_date <= end_date,
            SalesInvoice.status.in_(["issued", "partially_paid", "paid"]),
        )
        .group_by(SalesInvoiceLine.item_type)
    )
    line_results = dict((await session.execute(lines_stmt)).all())

    gross_milk = Decimal(str(line_results.get("milk", 0)))
    gross_cow = Decimal(str(line_results.get("animal", 0)))
    gross_other = Decimal(str(line_results.get("other", 0)))
    gross_total = gross_milk + gross_cow + gross_other

    # Pro-rate the net invoice total across item types so the breakdown sums
    # to total_invoiced (net of discounts).
    if gross_total > 0:
        milk_rev = (gross_milk / gross_total * total_invoiced).quantize(Decimal("0.01"))
        cow_rev = (gross_cow / gross_total * total_invoiced).quantize(Decimal("0.01"))
        other_rev = total_invoiced - milk_rev - cow_rev  # remainder to avoid rounding gap
    else:
        milk_rev = cow_rev = other_rev = Decimal("0.00")

    # 2. All costs and cash collected in date range in a single scalar subquery round trip
    costs_stmt = select(
        select(func.coalesce(func.sum(SalePayment.amount), 0))
        .where(
            SalePayment.payment_date >= start_date,
            SalePayment.payment_date <= end_date,
            SalePayment.status == "paid",
        )
        .scalar_subquery()
        .label("cash_collected"),
        select(func.coalesce(func.sum(Cow.purchase_price), 0))
        .where(
            Cow.acquisition_date >= start_date,
            Cow.acquisition_date <= end_date,
            Cow.is_archived == False,
        )
        .scalar_subquery()
        .label("cow_acq"),
        select(func.coalesce(func.sum(FeedingRecord.cost), 0))
        .where(
            FeedingRecord.feeding_date >= start_date,
            FeedingRecord.feeding_date <= end_date,
            FeedingRecord.is_archived == False,
        )
        .scalar_subquery()
        .label("feed_cost"),
        select(func.coalesce(func.sum(Expense.amount), 0))
        .where(
            Expense.expense_date >= start_date,
            Expense.expense_date <= end_date,
            Expense.is_archived == False,
            Expense.is_void == False,
        )
        .scalar_subquery()
        .label("gen_exp"),
        select(func.coalesce(func.sum(HealthRecord.cost), 0))
        .where(
            HealthRecord.record_date >= start_date,
            HealthRecord.record_date <= end_date,
            HealthRecord.is_archived == False,
        )
        .scalar_subquery()
        .label("health_cost"),
        select(func.coalesce(func.sum(BreedingRecord.cost), 0))
        .where(
            BreedingRecord.seed_date >= start_date,
            BreedingRecord.seed_date <= end_date,
            BreedingRecord.is_archived == False,
        )
        .scalar_subquery()
        .label("breeding_cost"),
        select(func.coalesce(func.sum(SalaryPayment.net_paid), 0))
        .where(
            SalaryPayment.paid_date >= start_date,
            SalaryPayment.paid_date <= end_date,
            SalaryPayment.status == "paid",
        )
        .scalar_subquery()
        .label("salary_paid"),
        select(func.coalesce(func.sum(MillCharge.amount), 0))
        .where(
            MillCharge.charge_date >= start_date,
            MillCharge.charge_date <= end_date,
            MillCharge.is_archived == False,
            MillCharge.is_void == False,
        )
        .scalar_subquery()
        .label("mill_cost"),
    )
    costs_row = (await session.execute(costs_stmt)).first()

    daily_log_feed_cost = Decimal(str((await session.execute(
        select(func.coalesce(func.sum(FeedingLogItem.total_cost), 0))
        .join(FeedingLog, FeedingLog.feeding_log_id == FeedingLogItem.feeding_log_id)
        .where(FeedingLog.feeding_date >= start_date, FeedingLog.feeding_date <= end_date)
    )).scalar_one() or 0))
    feed_purchases_cash = Decimal(str((await session.execute(
        select(func.coalesce(func.sum(FeedStockEntry.total_cost), 0)).where(
            FeedStockEntry.entry_date >= start_date, FeedStockEntry.entry_date <= end_date,
            FeedStockEntry.is_archived == False,
        )
    )).scalar_one() or 0))

    cash_collected = Decimal(str(costs_row.cash_collected or 0))
    cow_acq = Decimal(str(costs_row.cow_acq or 0))
    feed_cost = Decimal(str(costs_row.feed_cost or 0)) + daily_log_feed_cost
    gen_exp = Decimal(str(costs_row.gen_exp or 0))
    health_cost = Decimal(str(costs_row.health_cost or 0))
    breeding_cost = Decimal(str(costs_row.breeding_cost or 0))
    health_and_breeding = health_cost + breeding_cost
    salary_paid = Decimal(str(costs_row.salary_paid or 0))
    mill_cost = Decimal(str(costs_row.mill_cost or 0))

    total_costs = (
        cow_acq + feed_cost + gen_exp + health_and_breeding + salary_paid + mill_cost
    )

    accrual_net_profit = total_invoiced - total_costs
    cash_net_margin = cash_collected - total_costs
    margin_percent = (
        (accrual_net_profit / total_invoiced * 100).quantize(Decimal("0.01"))
        if total_invoiced > 0
        else Decimal("0.00")
    )

    return ProfitabilityReport(
        start_date=start_date,
        end_date=end_date,
        milk_revenue=milk_rev,
        cow_sales_revenue=cow_rev,
        other_sales_revenue=other_rev,
        total_invoiced_revenue=total_invoiced,
        cash_collected=cash_collected,
        receivables_uncollected=uncollected,
        cow_acquisition_cost=cow_acq,
        feed_consumption_cost=feed_cost,
        feed_purchases_cash=feed_purchases_cash,
        general_expenses=gen_exp,
        health_and_breeding_cost=health_and_breeding,
        labor_salary_paid=salary_paid,
        mill_charges=mill_cost,
        total_costs=total_costs,
        accrual_net_profit=accrual_net_profit,
        cash_net_margin=cash_net_margin,
        profit_margin_percent=margin_percent,
    )
