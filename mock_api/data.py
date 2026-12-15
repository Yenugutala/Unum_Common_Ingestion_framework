import datetime as dt
import random

R = random.Random(42)


def _now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ts(days=30):
    return (dt.datetime.now() - dt.timedelta(days=R.uniform(0.1, days))).strftime("%Y-%m-%d %H:%M:%S")


def _date(y0=2015, y1=2026):
    return (dt.date(y0, 1, 1) + dt.timedelta(days=R.randint(0, (y1 - y0) * 365))).isoformat()


FIRST = ["Ava", "Liam", "Noah", "Emma", "Mia", "Lucas", "Zoe", "Ethan", "Ivy", "Owen", "Ruby", "Leo"]
LAST = ["Smith", "Patel", "Garcia", "Chen", "Brown", "Khan", "Lopez", "Wilson", "Nguyen", "Davis"]
STATES = ["ME", "TN", "SC", "NY", "TX", "CA", "FL", "OH"]

FINEOS = {
    "CLAIM": dict(
        description="Disability and life claims lodged against policies", pk="CLAIM_ID", available=True,
        make=lambda i: {"CLAIM_ID": f"CLM-{i:06d}", "POLICY_ID": f"POL-{R.randint(1, 500):05d}",
                        "CLAIM_STATUS": R.choice(["OPEN", "PENDING", "APPROVED", "DENIED", "CLOSED"]),
                        "CLAIM_AMOUNT": f"{R.uniform(250, 75000):.2f}", "INCIDENT_DATE": _date(2022),
                        "LAST_UPDATED": _ts()}),
    "PAYMENT": dict(
        description="Benefit payments issued for approved claims", pk="PAYMENT_ID", available=True,
        make=lambda i: {"PAYMENT_ID": f"PAY-{i:07d}", "CLAIM_ID": f"CLM-{R.randint(1, 300):06d}",
                        "AMOUNT": f"{R.uniform(50, 9000):.2f}", "PAYMENT_DATE": _date(2023),
                        "PAYMENT_METHOD": R.choice(["ACH", "CHECK", "WIRE"]), "LAST_UPDATED": _ts()}),
    "ABSENCE_CASE": dict(
        description="Employee leave and absence cases", pk="CASE_ID", available=True,
        make=lambda i: {"CASE_ID": f"ABS-{i:06d}", "EMPLOYEE_ID": str(R.randint(10000, 99999)),
                        "START_DATE": _date(2024), "END_DATE": _date(2025),
                        "REASON": R.choice(["MEDICAL", "FAMILY", "MATERNITY", "MILITARY"]),
                        "LAST_UPDATED": _ts()}),
    "PARTY": dict(
        description="Customers and claimants (contains PII)", pk="PARTY_ID", available=True,
        make=lambda i: {"PARTY_ID": f"PTY-{i:06d}", "FIRST_NAME": R.choice(FIRST), "LAST_NAME": R.choice(LAST),
                        "DATE_OF_BIRTH": _date(1955, 2000), "STATE": R.choice(STATES), "LAST_UPDATED": _ts()}),
    "BENEFIT_RIGHT": dict(description="Benefit entitlements — async API not built yet", pk="BENEFIT_ID",
                          available=False, make=None),
}

WORKDAY = {
    "WORKER": dict(
        description="Active workers report (RaaS, JSON)", pk="EMPLOYEE_ID",
        make=lambda i: {"EMPLOYEE_ID": str(100000 + i), "WORKER_NAME": f"{R.choice(FIRST)} {R.choice(LAST)}",
                        "HIRE_DATE": _date(2010), "DEPARTMENT": R.choice(["Claims", "Finance", "IT", "HR", "Sales"]),
                        "JOB_TITLE": R.choice(["Analyst", "Engineer", "Manager", "Specialist"]),
                        "LOCATION": R.choice(["Portland", "Chattanooga", "Columbia", "Remote"])}),
    "ORGANIZATION": dict(
        description="Supervisory organizations report", pk="ORG_ID",
        make=lambda i: {"ORG_ID": f"ORG-{i:04d}", "ORG_NAME": f"{R.choice(['Claims', 'IT', 'Finance'])} Team {i}",
                        "MANAGER_ID": str(100000 + R.randint(1, 120)), "COST_CENTER": f"CC{R.randint(100, 999)}"}),
}


def extra_value(name):
    n = name.upper()
    if "DATE" in n:
        return _date
    if any(x in n for x in ("AMOUNT", "SCORE", "RATE")):
        return lambda: f"{R.uniform(1, 999):.2f}"
    return lambda: R.choice(["WEB", "PHONE", "BRANCH", "PARTNER"])


class Store:
    """In-memory source system that keeps changing between calls."""

    def __init__(self, spec, n):
        self.spec, self.next_id, self.extra = spec, n + 1, {}
        self.rows = {r[spec["pk"]]: r for r in (self.make(i) for i in range(1, n + 1))}

    def make(self, i):
        row = self.spec["make"](i)
        row.update({c: f() for c, f in self.extra.items()})
        return row

    def add_column(self, name):
        """Persistent source schema change: every row (existing and future) now carries the column."""
        f = extra_value(name)
        self.extra[name] = f
        for r in self.rows.values():
            r[name] = f()

    def activity(self, inserts=3, updates=2, deletes=0, stamp=True):
        pk = self.spec["pk"]
        for key in R.sample(list(self.rows), min(updates, len(self.rows))):
            row = self.make(0)
            row[pk] = key
            self.rows[key] = row
            if stamp:
                row["LAST_UPDATED"] = _now()
        for key in R.sample(list(self.rows), min(deletes, len(self.rows))):
            del self.rows[key]
        for _ in range(inserts):
            row = self.make(self.next_id)
            if stamp:
                row["LAST_UPDATED"] = _now()
            self.rows[row[pk]] = row
            self.next_id += 1


FINEOS_STORES = {k: Store(v, 150) for k, v in FINEOS.items() if v["available"]}
WORKDAY_STORES = {"WORKER": Store(WORKDAY["WORKER"], 120), "ORGANIZATION": Store(WORKDAY["ORGANIZATION"], 25)}
