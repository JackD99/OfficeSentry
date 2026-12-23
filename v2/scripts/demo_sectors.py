"""The kinds of firm in the public demo (``demo_msp.py``): who works there, what they keep in SharePoint and who
they work with. Every name is made up and every address is under .example, which can never belong to anyone.
"""

from __future__ import annotations

from dataclasses import dataclass

FIRST_NAMES = """
Olivia James Amelia Oliver Isla George Ava Harry Mia Noah Sophie Jack Grace Leo Freya Arthur Emily Oscar Lily
Charlie Ella Henry Ruby Thomas Chloe William Evie Alfie Poppy Jacob Zara Samuel Imogen Daniel Maya Joseph Priya
Aaron Hannah Rhys Megan Owen Niamh Callum Aisha Ethan Fatima Tomasz Agnieszka Kofi Abena Rajesh Meera Hassan
Leila Dylan Bethan Gareth Eilidh Hamish Fiona Stuart Karen Neil Tracey Darren Joanne Martin Helen Colin Sandra
Kwame Yasmin Imran Sunita Vikram Anita Marta Piotr Ioana Andrei Chiara Lukas Femi Ngozi Tunde Wei Mei Linh Minh
Rosie Toby Harriet Felix Matilda Jude Florence Seb Nadia Omar Carys Iwan Morag Ewan Siobhan Declan Orla
""".split()

LAST_NAMES = """
Ashdown Barrowby Calloway Dunstall Ellerby Fenwick Garside Hathersage Inglethorpe Jephcott Kirkbride Lathom
Merrifield Nettleton Oakden Penrose Quarmby Ramsbottom Shawcross Thistlewood Underhill Verity Wetherby Yardley
Ackroyd Birtwell Crabtree Dewhurst Entwistle Farnworth Greenhalgh Hollinshead Illingworth Jagger Kershaw
Longbottom Murgatroyd Nuttall Ormerod Pickles Radcliffe Sutcliffe Tattersall Uttley Wolstenholme Patel Sharma
Okafor Mensah Adeyemi Hussain Begum Rahman Kaur Nowak Kowalczyk Wisniewski Popescu Ionescu Nguyen Tran Chen
Silva Costa Moretti Lindqvist Haddad Farouk Chaudhry Iyer Nair Boateng Owusu Llewellyn Pritchard Gwynne Bevan
Rhydderch MacAskill Drummond Kinnear Galbraith Lockhart Buchan Rafferty Quigley Hanratty Brannigan Loughlin
Tremayne Pascoe Trevithick Polglase Nankivell Chegwin Bickerstaff Cholmondeley Featherby Holroyd Midgley
""".split()


@dataclass(frozen=True)
class Sector:
    departments: dict[str, str]  # department -> what most people in it do; the first has the most say
    lead: str  # the job title of whoever looks after IT there
    sites: tuple[tuple, ...]  # SharePoint sites: (address, title, folders or None)
    mailboxes: tuple[tuple[str, str, float], ...]  # shared mailboxes: (alias, name, GB)
    outside: tuple[tuple[str, str], ...]  # people outside they work with: (address, name)
    teams: tuple[str, ...]
    app: str  # the software the business runs on, and who makes it
    app_maker: str
    letters: str = "Invoice"  # what an old mail flow rule still copies to an archive
    holds: bool = False  # keeps some mailboxes on hold for legal reasons
    macs: float = 0.0  # the share of its computers that are Macs


COMMON_SITES = (("finance", "Finance", None), ("marketing", "Marketing", None), ("intranet", "Staff Intranet", None))


def _sector(sites, mailboxes, outside, teams, departments, **more) -> Sector:
    first = tuple((alias, name, size) for alias, name, size in mailboxes)
    rest = (("accounts", "Accounts", 31.4), ("meetingroom", "Meeting room", 0.1))
    return Sector(
        departments=departments,
        sites=(*sites, *COMMON_SITES),
        mailboxes=(*first, *rest),
        outside=outside,
        teams=teams,
        **more,
    )


SECTORS: dict[str, Sector] = {
    "Wholesale": _sector(
        (("orders", "Orders and Stock", ["Purchase orders", "Price lists", "Stock counts", "Supplier forms"]),),
        (("sales", "Sales", 22.7), ("info", "Info", 6.4)),
        (
            ("orders@packwell.example", "Packwell Orders"),
            ("j.okafor@brightpath.example", "Jide Okafor"),
            ("stock@coldstore.example", "Cold Store Stock Desk"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Sales floor", "Warehouse", "New products", "Trade shows"),
        {
            "Operations": "Operations Coordinator",
            "Sales": "Account Executive",
            "Warehouse": "Stock Controller",
            "Finance": "Accounts Assistant",
            "Marketing": "Marketing Executive",
            "Customer Service": "Customer Service Adviser",
        },
        lead="IT Manager",
        app="Stock Manager",
        app_maker="Stock Manager Software",
    ),
    "Dental": _sector(
        (
            ("patient-records", "Patient Records", ["Consent forms", "Treatment plans", "Lab dockets"]),
            ("practice", "Practice Management", ["Rotas", "Policies", "Compliance", "Equipment manuals"]),
        ),
        (("reception", "Reception", 38.9), ("referrals", "Referrals", 12.1)),
        (
            ("accounts@hollisbooks.example", "Hollis Bookkeeping"),
            ("dr.lee@orthoclinic.example", "Dr Lee (orthodontics)"),
            ("lab@crownlab.example", "Crown Lab"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Practice managers", "Clinical team", "New patients", "Refurbishment"),
        {
            "Reception": "Receptionist",
            "Clinical": "Dental Nurse",
            "Operations": "Practice Coordinator",
            "Finance": "Accounts Assistant",
            "HR": "HR Adviser",
        },
        lead="Practice Systems Manager",
        app="Appointment Book",
        app_maker="Appointment Book Software",
        letters="Referral",
    ),
    "Legal": _sector(
        (("clients", "Matters", ["Live matters", "Engagement letters", "Closed matters", "Court bundles"]),),
        (("enquiries", "New enquiries", 9.3), ("completions", "Completions", 27.5)),
        (
            ("clerks@northchambers.example", "North Chambers clerks"),
            ("j.okafor@brightpath.example", "Jide Okafor"),
            ("searches@landsearch.example", "Land Search"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Conveyancing", "Litigation", "Partners", "Know-how"),
        {
            "Conveyancing": "Conveyancer",
            "Litigation": "Solicitor",
            "Private Client": "Legal Executive",
            "Operations": "Legal Secretary",
            "Finance": "Legal Cashier",
        },
        lead="Practice Manager",
        app="Matter Centre",
        app_maker="Matter Centre Software",
        letters="Undertaking",
        holds=True,
    ),
    "Construction": _sector(
        (
            ("projects", "Live Projects", ["Drawings", "Site reports", "Valuations", "Snagging photos"]),
            ("tenders", "Tenders", ["Submitted", "In progress", "Templates"]),
        ),
        (("estimating", "Estimating", 41.2), ("plant", "Plant hire", 8.8)),
        (
            ("qs@measuredworks.example", "Measured Works"),
            ("site@steelandframe.example", "Steel and Frame"),
            ("drawings@gridlineplans.example", "Gridline Plans"),
            ("claims@surebuild.example", "Surebuild Claims"),
        ),
        ("Site managers", "Estimating", "Health and safety", "Riverside phase 2"),
        {
            "Projects": "Site Manager",
            "Operations": "Site Supervisor",
            "Estimating": "Estimator",
            "Commercial": "Quantity Surveyor",
            "Finance": "Accounts Assistant",
            "HR": "HR Adviser",
        },
        lead="IT and Systems Manager",
        app="Job Costing",
        app_maker="Job Costing Software",
        letters="Variation",
    ),
    "Creative": _sector(
        (
            ("projects", "Projects", ["Artwork", "Proofs", "Contracts", "Photography"]),
            ("archive", "Archive", ["2022", "2023", "2024"]),
        ),
        (("hello", "Hello", 14.6), ("submissions", "Submissions", 29.7)),
        (
            ("studio@palettehouse.example", "Palette House"),
            ("print@inkandbind.example", "Ink and Bind"),
            ("rights@foreignrights.example", "Foreign Rights Desk"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Studio", "Production", "Pitches", "Awards"),
        {
            "Production": "Producer",
            "Design": "Designer",
            "Editorial": "Editor",
            "Operations": "Studio Coordinator",
            "Finance": "Bookkeeper",
        },
        lead="Studio Manager",
        app="Asset Library",
        app_maker="Asset Library Software",
        letters="Contract",
        macs=0.7,
    ),
    "Healthcare": _sector(
        (
            ("care-records", "Care Records", ["Care plans", "Medication", "Referrals", "Incident forms"]),
            ("rotas", "Rotas and Training", ["Rotas", "Training records", "Agency staff"]),
        ),
        (("reception", "Reception", 33.8), ("referrals", "Referrals", 11.9)),
        (
            ("pharmacy@wellcross.example", "Wellcross Pharmacy"),
            ("inspector@carereview.example", "Care Review"),
            ("agency@bankstaffing.example", "Bank Staffing"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Managers", "Clinical leads", "Safeguarding", "Training"),
        {
            "Care": "Care Coordinator",
            "Clinical": "Nurse",
            "Operations": "Operations Coordinator",
            "Reception": "Receptionist",
            "Finance": "Accounts Assistant",
            "HR": "HR Adviser",
        },
        lead="IT and Records Manager",
        app="Care Planner",
        app_maker="Care Planner Software",
        letters="Referral",
        holds=True,
    ),
    "Education": _sector(
        (
            ("staff-shared", "Staff Shared", ["Schemes of work", "Assessment", "Trips", "Policies"]),
            ("safeguarding", "Safeguarding", ["Referrals", "Training", "Case files"]),
        ),
        (("office", "School office", 36.5), ("admissions", "Admissions", 13.3)),
        (
            ("ed.psych@learnwell.example", "Learnwell Psychology"),
            ("catering@lunchhall.example", "Lunch Hall Catering"),
            ("governor@trustees.example", "Chair of trustees"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("All staff room", "Senior leaders", "Pastoral", "Curriculum"),
        {
            "Teaching": "Teacher",
            "Support": "Teaching Assistant",
            "Operations": "Site Officer",
            "Admissions": "Admissions Officer",
            "Finance": "Finance Officer",
            "HR": "HR Officer",
        },
        lead="Network Manager",
        app="School Records",
        app_maker="School Records Software",
        letters="Safeguarding referral",
    ),
    "Logistics": _sector(
        (
            ("deliveries", "Deliveries", ["Proof of delivery", "Route plans", "Customs forms", "Damage photos"]),
            ("fleet", "Fleet", ["Service records", "Inspections", "Driver files"]),
        ),
        (("transport", "Transport desk", 44.9), ("bookings", "Bookings", 25.1)),
        (
            ("customs@clearport.example", "Clearport Customs"),
            ("depot@northdock.example", "North Dock Depot"),
            ("fuel@fuelcards.example", "Fuel Cards"),
            ("claims@surebuild.example", "Surebuild Claims"),
        ),
        ("Transport desk", "Depot managers", "Fleet", "Peak season"),
        {
            "Operations": "Transport Planner",
            "Warehouse": "Warehouse Supervisor",
            "Drivers": "Driver",
            "Customer Service": "Customer Service Adviser",
            "Finance": "Accounts Assistant",
            "HR": "HR Adviser",
        },
        lead="IT Manager",
        app="Route Planner",
        app_maker="Route Planner Software",
    ),
    "Engineering": _sector(
        (
            ("designs", "Designs", ["Drawings", "Test results", "Change requests", "Models"]),
            ("quality", "Quality", ["Audits", "Calibration", "Work instructions"]),
        ),
        (("quotes", "Quotes", 19.4), ("purchasing", "Purchasing", 23.6)),
        (
            ("lab@materialtest.example", "Material Test Lab"),
            ("sales@precisionparts.example", "Precision Parts"),
            ("j.okafor@brightpath.example", "Jide Okafor"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Design office", "Production", "Quality", "New product"),
        {
            "Engineering": "Design Engineer",
            "Production": "Production Technician",
            "Operations": "Production Planner",
            "Quality": "Quality Inspector",
            "Sales": "Technical Sales Engineer",
            "Finance": "Accounts Assistant",
        },
        lead="IT Manager",
        app="Works Order",
        app_maker="Works Order Software",
        letters="Certificate",
    ),
    "Finance": _sector(
        (("clients", "Clients", ["Client files", "Engagement letters", "Year end", "Payroll"]),),
        (("enquiries", "New enquiries", 7.7), ("payroll", "Payroll", 18.2)),
        (
            ("ops@fundplatform.example", "Fund Platform"),
            ("j.okafor@brightpath.example", "Jide Okafor"),
            ("compliance@ruleready.example", "Rule Ready Compliance"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Client advisers", "Compliance", "Year end", "Business development"),
        {
            "Client Services": "Client Manager",
            "Compliance": "Compliance Officer",
            "Operations": "Administrator",
            "Finance": "Finance Assistant",
        },
        lead="Operations Manager",
        app="Client Ledger",
        app_maker="Client Ledger Software",
        letters="Complaint",
        holds=True,
    ),
    "Food and drink": _sector(
        (("recipes", "Production", ["Recipes", "Batch records", "Labels", "Hygiene audits"]),),
        (("orders", "Orders", 21.3), ("events", "Events", 5.9)),
        (
            ("orders@packwell.example", "Packwell Orders"),
            ("audit@foodcheck.example", "Food Check"),
            ("depot@northdock.example", "North Dock Depot"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Production", "Sales and events", "Food safety", "Rebrand"),
        {
            "Production": "Production Operative",
            "Sales": "Account Manager",
            "Operations": "Shift Manager",
            "Marketing": "Marketing Executive",
            "Finance": "Accounts Assistant",
        },
        lead="Systems Manager",
        app="Batch Tracker",
        app_maker="Batch Tracker Software",
    ),
    "Property": _sector(
        (
            ("properties", "Properties", ["Tenancies", "Inspections", "Gas certificates", "Photos"]),
            ("repairs", "Repairs", ["Open jobs", "Contractors", "Completed"]),
        ),
        (("lettings", "Lettings", 34.4), ("repairs", "Repairs", 40.7)),
        (
            ("jobs@fixfast.example", "Fix Fast Repairs"),
            ("surveys@measuredworks.example", "Measured Works"),
            ("searches@landsearch.example", "Land Search"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Repairs desk", "Lettings", "Compliance", "New homes"),
        {
            "Housing": "Property Officer",
            "Repairs": "Repairs Coordinator",
            "Operations": "Administrator",
            "Customer Service": "Customer Service Adviser",
            "Finance": "Income Officer",
            "HR": "HR Adviser",
        },
        lead="IT Manager",
        app="Property Ledger",
        app_maker="Property Ledger Software",
        letters="Notice to quit",
    ),
    "Services": _sector(
        (("candidates", "Candidates", ["CVs", "Contracts", "Timesheets", "Interview notes"]),),
        (("jobs", "Jobs", 30.6), ("timesheets", "Timesheets", 16.8)),
        (
            ("payroll@umbrellapay.example", "Umbrella Pay"),
            ("hr@northdock.example", "North Dock HR"),
            ("checks@screenright.example", "Screen Right"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Consultants", "Permanent desk", "Temp desk", "Business development"),
        {
            "Permanent": "Recruitment Consultant",
            "Temps": "Resourcer",
            "Operations": "Compliance Administrator",
            "Finance": "Payroll Assistant",
        },
        lead="Office Manager",
        app="Candidate Tracker",
        app_maker="Candidate Tracker Software",
        letters="Contract",
    ),
    "Hospitality": _sector(
        (
            ("bookings", "Events and Bookings", ["Weddings", "Conferences", "Menus", "Floor plans"]),
            ("operations", "Operations", ["Rotas", "Checklists", "Maintenance"]),
        ),
        (("reservations", "Reservations", 46.1), ("events", "Events", 17.5)),
        (
            ("groups@travelagents.example", "Group Travel Agents"),
            ("linen@cleanpress.example", "Clean Press Linen"),
            ("audit@foodcheck.example", "Food Check"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Front of house", "Kitchen", "Events", "Refurbishment"),
        {
            "Front of House": "Receptionist",
            "Kitchen": "Chef",
            "Operations": "Duty Manager",
            "Events": "Events Coordinator",
            "Finance": "Accounts Assistant",
            "HR": "HR Adviser",
        },
        lead="Group IT Manager",
        app="Room Diary",
        app_maker="Room Diary Software",
        letters="Booking",
    ),
    "Retail": _sector(
        (
            ("stores", "Stores", ["Planograms", "Price lists", "Health and safety", "Opening checks"]),
            ("buying", "Buying", ["Suppliers", "Seasonal ranges", "Samples"]),
        ),
        (("customercare", "Customer care", 28.4), ("buying", "Buying", 15.2)),
        (
            ("orders@packwell.example", "Packwell Orders"),
            ("range@greenstock.example", "Green Stock"),
            ("cards@tillpoint.example", "Till Point Payments"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Store managers", "Buying", "Online shop", "Christmas range"),
        {
            "Stores": "Store Supervisor",
            "Buying": "Buyer",
            "Operations": "Operations Coordinator",
            "Marketing": "Marketing Executive",
            "Finance": "Accounts Assistant",
        },
        lead="IT Manager",
        app="Till Office",
        app_maker="Till Office Software",
    ),
    "Charity": _sector(
        (("projects", "Projects", ["Grant bids", "Case studies", "Volunteers", "Impact reports"]),),
        (("hello", "Hello", 12.8), ("fundraising", "Fundraising", 9.6)),
        (
            ("grants@openfund.example", "Open Fund"),
            ("chair@trustees.example", "Chair of trustees"),
            ("print@inkandbind.example", "Ink and Bind"),
            ("d.mason@masonaudit.example", "Dana Mason"),
        ),
        ("Everyone", "Fundraising", "Trustees", "Summer appeal"),
        {
            "Projects": "Project Officer",
            "Fundraising": "Fundraising Officer",
            "Operations": "Volunteer Coordinator",
            "Finance": "Finance Officer",
        },
        lead="Operations Manager",
        app="Donor Records",
        app_maker="Donor Records Software",
        letters="Gift aid",
    ),
}
