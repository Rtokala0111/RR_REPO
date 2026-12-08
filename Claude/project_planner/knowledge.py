"""Built-in delivery knowledge: phases, task templates, stage gates, test scenarios,
cutover steps and ROM effort norms. Everything here is plain data so it can be
tuned without touching the engine."""

# ---------------------------------------------------------------------------
# Roles. Task templates reference a role key; the engine resolves it to a named
# resource from the team list (matching role + module), falling back sensibly.
# ---------------------------------------------------------------------------
ROLES = {
    "DM": "Delivery Manager",
    "PM": "Project Manager",
    "SA": "Solution Architect",
    "FUNC": "Functional Consultant",
    "TECH": "Technical Consultant (ABAP/Integration)",
    "BASIS": "Basis / Infrastructure",
    "SEC": "Security / GRC",
    "DATA": "Data Migration Lead",
    "TEST": "Test Lead",
    "CUST_SPONSOR": "Customer Sponsor",
    "CUST_PM": "Customer Project Manager",
    "CUST_KU": "Customer Key User / Process Owner",
    "CUST_IT": "Customer IT",
}

VENDOR_ROLES = ["DM", "PM", "SA", "FUNC", "TECH", "BASIS", "SEC", "DATA", "TEST"]
CUSTOMER_ROLES = ["CUST_SPONSOR", "CUST_PM", "CUST_KU", "CUST_IT"]

# Fallback chain when nobody holds a role.
ROLE_FALLBACK = {
    "PM": ["DM"], "SA": ["FUNC", "PM"], "FUNC": ["SA"], "TECH": ["SA"],
    "BASIS": ["TECH", "CUST_IT"], "SEC": ["BASIS", "CUST_IT"], "DATA": ["FUNC", "TECH"],
    "TEST": ["FUNC", "PM"], "CUST_PM": ["CUST_SPONSOR"], "CUST_KU": ["CUST_PM"],
    "CUST_IT": ["CUST_PM"], "CUST_SPONSOR": ["CUST_PM"], "DM": ["PM"],
}

SAP_MODULES = {
    "FI": "Finance", "CO": "Controlling", "MM": "Materials Management",
    "SD": "Sales & Distribution", "PP": "Production Planning", "QM": "Quality Management",
    "PM": "Plant Maintenance", "EWM": "Extended Warehouse Mgmt", "WM": "Warehouse Mgmt",
    "TM": "Transportation Mgmt", "HCM": "Human Capital Mgmt", "SF": "SuccessFactors",
    "Ariba": "SAP Ariba", "BTP": "Business Technology Platform", "CPI": "Integration Suite / CPI",
    "PI/PO": "Process Integration", "ABAP": "ABAP Development", "Fiori": "Fiori / UI5",
    "BW": "BW / Analytics", "SAC": "SAP Analytics Cloud", "MDG": "Master Data Governance",
    "GRC": "GRC / Security", "Basis": "Basis / Technical", "IBP": "Integrated Business Planning",
    "FSCM": "Financial Supply Chain", "PS": "Project System", "Other": "Other / Non-SAP",
}

# ---------------------------------------------------------------------------
# Phases (SAP Activate by default). share = default share of calendar duration
# and effort when the SOW does not give explicit phase dates.
# ---------------------------------------------------------------------------
METHODOLOGIES = {
    "SAP Activate": [
        ("Prepare", 0.08), ("Explore", 0.22), ("Realize", 0.40),
        ("Deploy", 0.18), ("Hypercare", 0.12),
    ],
    "Waterfall": [
        ("Initiation", 0.07), ("Requirements & Design", 0.23), ("Build", 0.35),
        ("Test", 0.20), ("Deploy", 0.07), ("Hypercare", 0.08),
    ],
    "Upgrade / Conversion": [
        ("Prepare", 0.10), ("Sandbox Conversion", 0.20), ("Dev/QA Conversion", 0.30),
        ("Testing", 0.22), ("Production Cutover", 0.08), ("Hypercare", 0.10),
    ],
    "Agile": [
        ("Inception", 0.10), ("Sprint 1", 0.15), ("Sprint 2", 0.15), ("Sprint 3", 0.15),
        ("Hardening & Test", 0.20), ("Release", 0.10), ("Hypercare", 0.15),
    ],
}

# Generic task templates per phase *position* bucket. The engine maps each
# methodology phase to one of these buckets.
# Tuple: (task, role, deliverable, per_module?, effort_hours)
PHASE_BUCKET = {
    "Prepare": "init", "Initiation": "init", "Inception": "init",
    "Explore": "design", "Requirements & Design": "design", "Sandbox Conversion": "design",
    "Realize": ["build", "test"], "Build": "build", "Dev/QA Conversion": "build",
    "Sprint 1": "build", "Sprint 2": "build", "Sprint 3": "build",  # a list = phase spans buckets (split 60/40)
    "Test": "test", "Testing": "test", "Hardening & Test": "test",
    "Deploy": "deploy", "Production Cutover": "deploy", "Release": "deploy",
    "Hypercare": "run",
}

TASK_TEMPLATES = {
    "init": [
        ("Project kick-off (internal & customer)", "PM", "Kick-off deck", False, 16),
        ("Project charter, governance & RACI sign-off", "PM", "Project charter", False, 16),
        ("Stakeholder & contact matrix baseline", "PM", "Contact matrix", False, 6),
        ("Detailed project plan baseline", "PM", "Baselined plan", False, 16),
        ("System landscape & access provisioning", "BASIS", "Access confirmation", False, 16),
        ("Customer team onboarding & key user nomination", "CUST_PM", "Key user list", False, 8),
        ("QADRI log & risk register set-up", "PM", "QADRI log", False, 4),
        ("Prepare phase quality gate", "DM", "Gate 1 sign-off", False, 4),
    ],
    "design": [
        ("Fit-to-standard / requirement workshops - {m}", "FUNC", "Workshop minutes", True, 40),
        ("Delta requirements & gap list - {m}", "FUNC", "Gap list", True, 16),
        ("Functional specifications (RICEFW) - {m}", "FUNC", "Functional specs", True, 24),
        ("Solution architecture & integration design", "SA", "Solution design doc", False, 32),
        ("Data migration strategy & object list", "DATA", "Migration strategy", False, 16),
        ("Security & authorization concept", "SEC", "Role design", False, 16),
        ("Test strategy (UT/SIT/UAT) & entry/exit criteria", "TEST", "Test strategy", False, 16),
        ("Business process design sign-off", "CUST_KU", "Signed BPD", False, 8),
        ("Explore / design quality gate", "DM", "Gate 2 sign-off", False, 4),
    ],
    "build": [
        ("Configuration - {m}", "FUNC", "Configured system", True, 80),
        ("Technical specifications", "TECH", "Technical specs", False, 24),
        ("RICEFW development", "TECH", "Developed objects", False, 0),  # effort from RICEFW list
        ("Unit test script preparation", "@UT_AUTHOR", "UT scripts", False, 16),
        ("Unit testing & evidence - {m}", "FUNC", "UT evidence", True, 24),
        ("Data migration build & mock load 1", "DATA", "Mock 1 report", False, 40),
        ("Role build & SoD check", "SEC", "Roles in QA", False, 24),
        ("SIT script preparation", "@SIT_AUTHOR", "SIT scripts", False, 24),
        ("Realize / build quality gate", "DM", "Gate 3 sign-off", False, 4),
    ],
    "test": [
        ("SIT cycle 1 execution", "TEST", "SIT C1 report", False, 40),
        ("SIT cycle 2 / regression", "TEST", "SIT C2 report", False, 32),
        ("Defect triage & fix", "TECH", "Defect log", False, 40),
        ("UAT script preparation", "@UAT_AUTHOR", "UAT scripts", False, 16),
        ("UAT execution & sign-off", "CUST_KU", "UAT sign-off", False, 40),
        ("Data migration mock load 2 / dress rehearsal", "DATA", "Mock 2 report", False, 32),
        ("Test exit quality gate", "DM", "Test exit sign-off", False, 4),
    ],
    "deploy": [
        ("End-user training & material", "FUNC", "Training material", False, 24),
        ("Cutover plan finalization & rehearsal", "PM", "Cutover plan", False, 16),
        ("Production readiness check", "BASIS", "PRC checklist", False, 8),
        ("Go / No-Go decision", "CUST_SPONSOR", "Go/No-Go minutes", False, 2),
        ("Production cutover execution", "PM", "Cutover log", False, 40),
        ("Go-live", "DM", "Go-live confirmation", False, 4),
    ],
    "run": [
        ("Hypercare support & daily triage", "FUNC", "Hypercare log", False, 80),
        ("Knowledge transfer to support team", "SA", "KT sign-off", False, 16),
        ("Lessons learned & project closure", "PM", "Closure report", False, 8),
        ("Hypercare exit quality gate", "DM", "Closure sign-off", False, 4),
    ],
}

STAGE_GATES = [
    # (gate, after bucket, criteria, approver role)
    ("Gate 1 - Prepare Exit", "init",
     "Charter & RACI signed; plan baselined; access provisioned; key users nominated", "CUST_SPONSOR"),
    ("Gate 2 - Design Exit", "design",
     "Fit-gap & BPD signed; FS approved; test strategy approved; open design QADRI < 5", "CUST_SPONSOR"),
    ("Gate 3 - Build Exit", "build",
     "Config & RICEFW complete; UT passed with evidence; Mock 1 reconciled; SIT scripts approved", "CUST_PM"),
    ("Gate 4 - Test Exit / Go-No-Go", "test",
     "SIT & UAT signed; no open P1/P2 defects; Mock 2 reconciled; cutover rehearsed", "CUST_SPONSOR"),
    ("Gate 5 - Hypercare Exit", "run",
     "Hypercare SLAs met for 2 weeks; KT signed; open tickets handed to AMS", "CUST_SPONSOR"),
]

# ---------------------------------------------------------------------------
# ROM / effort norms (person-days) for RICEFW by complexity.
# ---------------------------------------------------------------------------
RICEFW_TYPES = {
    "R": "Report", "I": "Interface", "C": "Conversion", "E": "Enhancement",
    "F": "Form", "W": "Workflow", "X": "Fiori App / Extension",
}
RICEFW_EFFORT_DAYS = {  # (functional days, technical days) per complexity
    "R": {"Low": (1, 3), "Medium": (2, 6), "High": (4, 12)},
    "I": {"Low": (2, 5), "Medium": (3, 10), "High": (5, 20)},
    "C": {"Low": (2, 4), "Medium": (3, 8), "High": (5, 15)},
    "E": {"Low": (1, 3), "Medium": (2, 7), "High": (4, 14)},
    "F": {"Low": (1, 3), "Medium": (2, 5), "High": (3, 9)},
    "W": {"Low": (2, 4), "Medium": (3, 8), "High": (5, 15)},
    "X": {"Low": (2, 5), "Medium": (3, 10), "High": (5, 20)},
}
# Configuration effort per module (functional days) by scope size.
MODULE_CONFIG_DAYS = {"Small": 15, "Medium": 30, "Large": 55}

# Overheads applied on top of build effort (share of functional+technical days).
ROM_OVERHEADS = {
    "Project Management": 0.12,
    "Solution Architecture": 0.06,
    "Testing Support (SIT/UAT)": 0.15,
    "Data Migration": 0.08,
    "Basis / Security": 0.06,
    "Training & OCM": 0.04,
    "Cutover & Hypercare": 0.08,
}

# Default blended day rates (editable in the UI, currency neutral).
DEFAULT_RATES = {
    "Functional": 800, "Technical": 700, "Project Management": 900,
    "Solution Architecture": 1100, "Testing Support (SIT/UAT)": 600,
    "Data Migration": 750, "Basis / Security": 750, "Training & OCM": 650,
    "Cutover & Hypercare": 750,
}

# ---------------------------------------------------------------------------
# Test scenario library (used when AI is off, and as seed context when on).
# ---------------------------------------------------------------------------
UT_SCENARIOS = {
    "FI": ["Post GL journal entry (FB50/Post General Journal Entries)", "Post vendor invoice (FB60)",
           "Post customer invoice (FB70)", "Outgoing payment run (F110)", "Asset acquisition (ABZON)",
           "Period open/close (OB52)"],
    "CO": ["Create cost center & assign (KS01)", "Internal order settlement (KO88)",
           "Assessment cycle run (KSU5)", "Product costing run (CK11N)"],
    "MM": ["Create purchase requisition (ME51N)", "Convert PR to PO (ME21N)", "Goods receipt (MIGO 101)",
           "Invoice verification (MIRO)", "Stock transfer (MIGO 311)", "Release strategy approval (ME29N)"],
    "SD": ["Create sales order (VA01)", "Pricing determination check", "Outbound delivery & PGI (VL01N)",
           "Billing document (VF01)", "Credit block release (VKM1)", "Returns order (VA01 RE)"],
    "PP": ["Create BOM & routing (CS01/CA01)", "MRP run (MD01N)", "Convert planned order (CO40)",
           "Production order confirmation (CO11N)", "Goods receipt for order (MIGO 101)"],
    "QM": ["Inspection lot creation on GR", "Results recording (QE51N)", "Usage decision (QA11)"],
    "PM": ["Create notification (IW21)", "Create & release maintenance order (IW31)",
           "Order confirmation (IW41)", "Preventive maintenance plan scheduling (IP10)"],
    "EWM": ["Inbound delivery & putaway", "Outbound wave & picking", "Physical inventory count"],
}
SIT_SCENARIOS = [
    ("P2P", "Procure-to-Pay", ["MM", "FI"], ["Create PR", "Approve & convert to PO", "Goods receipt",
        "Invoice receipt (3-way match)", "Payment run", "Verify GL/vendor balances"]),
    ("O2C", "Order-to-Cash", ["SD", "FI"], ["Create sales order", "Credit check", "Delivery & PGI",
        "Billing", "Post incoming payment", "Verify revenue & AR"]),
    ("P2M", "Plan-to-Make", ["PP", "MM", "CO"], ["Run MRP", "Convert planned order", "Release & issue components",
        "Confirm operations", "Goods receipt FG", "Order settlement & variances"]),
    ("R2R", "Record-to-Report", ["FI", "CO"], ["Post accruals", "Run depreciation", "Run allocations",
        "Foreign currency valuation", "Close period", "Financial statements review"]),
    ("A2R", "Acquire-to-Retire", ["FI", "PM"], ["Create asset", "Capitalize via PO", "Depreciation run",
        "Transfer asset", "Retire asset"]),
    ("M2S", "Maintain-to-Settle", ["PM", "MM", "CO"], ["Create notification", "Create order with components",
        "Issue spares", "Confirm labour", "Settle order"]),
    ("INT", "Interface end-to-end", ["CPI", "PI/PO", "ABAP"], ["Trigger outbound message", "Monitor middleware",
        "Verify target receipt", "Error & retry handling", "Reconcile counts"]),
]

# ---------------------------------------------------------------------------
# Cutover template. Offsets in hours relative to go-live (T0). Negative = before.
# ---------------------------------------------------------------------------
CUTOVER_TEMPLATE = [
    # (stage, activity, system, role, offset_hours, duration_hours, go_no_go_checkpoint)
    ("Pre-Cutover", "Freeze transports to production", "PRD", "BASIS", -336, 1, False),
    ("Pre-Cutover", "Import final transport list & validate", "PRD", "BASIS", -168, 8, False),
    ("Pre-Cutover", "Production user & role provisioning", "PRD", "SEC", -168, 16, False),
    ("Pre-Cutover", "Master data load (static) & reconciliation", "PRD", "DATA", -120, 24, False),
    ("Pre-Cutover", "Interface endpoints & certificates set to PRD", "CPI/PO", "TECH", -96, 8, False),
    ("Pre-Cutover", "Go/No-Go checkpoint 1 (readiness)", "-", "CUST_SPONSOR", -72, 1, True),
    ("Business Freeze", "Business transaction freeze in legacy", "Legacy", "CUST_KU", -48, 1, False),
    ("Business Freeze", "Legacy period close & balances extract", "Legacy", "CUST_IT", -46, 8, False),
    ("Data Load", "Transactional data load (open items, stock, balances)", "PRD", "DATA", -36, 16, False),
    ("Data Load", "Data reconciliation sign-off by business", "PRD", "CUST_KU", -20, 6, False),
    ("Data Load", "Go/No-Go checkpoint 2 (data)", "-", "CUST_SPONSOR", -12, 1, True),
    ("Go-Live", "Open posting periods & number ranges check", "PRD", "FUNC", -8, 2, False),
    ("Go-Live", "Activate background jobs & interfaces", "PRD", "BASIS", -4, 2, False),
    ("Go-Live", "Smoke test of critical transactions", "PRD", "FUNC", -2, 2, False),
    ("Go-Live", "Final Go-Live decision & communication", "-", "CUST_SPONSOR", 0, 1, True),
    ("Post Go-Live", "Hypercare war-room start & ticket triage", "PRD", "PM", 1, 8, False),
    ("Post Go-Live", "Day-1 batch job & interface monitoring", "PRD", "BASIS", 2, 8, False),
    ("Rollback", "Rollback trigger decision (if No-Go)", "-", "CUST_SPONSOR", 0, 1, True),
    ("Rollback", "Restore legacy as system of record & notify users", "Legacy", "CUST_IT", 1, 4, False),
]

QADRI_TYPES = ["Question", "Action", "Decision", "Risk", "Issue"]
STATUS_VALUES = ["Not Started", "In Progress", "Completed", "On Hold", "Cancelled"]
