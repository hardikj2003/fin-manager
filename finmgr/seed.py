"""Seed categories and merchant rules tuned for Indian bank/card statements."""

CATEGORIES = [
    # name, group, kind, tax_tag
    ("Groceries", "Essentials", "expense", None),
    ("Rent & Housing", "Essentials", "expense", None),
    ("Bills & Utilities", "Essentials", "expense", None),
    ("Fuel", "Essentials", "expense", None),
    ("Transport", "Essentials", "expense", None),
    ("Health & Medical", "Essentials", "expense", None),
    ("Health Insurance", "Essentials", "expense", "80D"),
    ("Life Insurance", "Financial", "expense", "80C"),
    ("Education", "Essentials", "expense", None),
    ("Food & Dining", "Lifestyle", "expense", None),
    ("Shopping", "Lifestyle", "expense", None),
    ("Travel", "Lifestyle", "expense", None),
    ("Entertainment", "Lifestyle", "expense", None),
    ("Subscriptions & Software", "Lifestyle", "expense", None),
    ("Personal Care", "Lifestyle", "expense", None),
    ("Gifts & Donations", "Lifestyle", "expense", None),
    ("Unlogged Cash", "Lifestyle", "expense", None),  # cash gone from your wallet that you never logged
    ("Cash Withdrawal", "Transfers", "transfer", None),
    ("Fees & Charges", "Financial", "expense", None),
    ("Taxes", "Financial", "expense", None),
    ("Loan EMI", "Financial", "expense", None),
    ("Investments", "Financial", "investment", None),
    ("People & P2P", "People", "p2p", None),
    ("Salary", "Income", "income", None),
    ("Interest", "Income", "income", None),
    ("Dividends", "Income", "income", None),
    ("Other Income", "Income", "income", None),
    ("Refunds & Cashback", "Income", "refund", None),
    ("Self Transfer", "Transfers", "transfer", None),
    ("Credit Card Payment", "Transfers", "cc_payment", None),
    ("Uncategorized", "Other", "expense", None),
]

# (pattern, category, kind-override or None). Matched case-insensitively as substrings
# of the counterparty first, then of the full description.
MERCHANT_RULES = [
    # Groceries & quick commerce
    ("ZEPTO", "Groceries"), ("BLINKIT", "Groceries"), ("GROFERS", "Groceries"),
    ("BIGBASKET", "Groceries"), ("BIG BASKET", "Groceries"), ("INSTAMART", "Groceries"),
    ("DMART", "Groceries"), ("AVENUE SUPERMARTS", "Groceries"), ("RELIANCE FRESH", "Groceries"),
    ("JIOMART", "Groceries"), ("MORE RETAIL", "Groceries"), ("SPENCER", "Groceries"),
    ("NATURES BASKET", "Groceries"), ("COUNTRY DELIGHT", "Groceries"), ("MILKBASKET", "Groceries"),
    # Food
    ("SWIGGY", "Food & Dining"), ("ZOMATO", "Food & Dining"), ("DOMINOS", "Food & Dining"),
    ("MCDONALD", "Food & Dining"), ("STARBUCKS", "Food & Dining"), ("KFC", "Food & Dining"),
    ("PIZZA HUT", "Food & Dining"), ("BURGER KING", "Food & Dining"), ("HALDIRAM", "Food & Dining"),
    ("CHAAYOS", "Food & Dining"), ("EATCLUB", "Food & Dining"), ("BARBEQUE NATION", "Food & Dining"),
    ("JUBILANT FOODWORKS", "Food & Dining"), ("SWISH", "Food & Dining"), ("WAFFLE", "Food & Dining"),
    ("RESTAURANT", "Food & Dining"), ("CAFE", "Food & Dining"), ("DHABA", "Food & Dining"),
    # Shopping
    ("AMAZON", "Shopping"), ("FLIPKART", "Shopping"), ("MYNTRA", "Shopping"), ("AJIO", "Shopping"),
    ("NYKAA", "Shopping"), ("MEESHO", "Shopping"), ("TATA CLIQ", "Shopping"), ("CROMA", "Shopping"),
    ("RELIANCE DIGITAL", "Shopping"), ("DECATHLON", "Shopping"), ("IKEA", "Shopping"),
    ("LENSKART", "Shopping"), ("FIRSTCRY", "Shopping"), ("PEPPERFRY", "Shopping"),
    ("URBAN COMPANY", "Personal Care"), ("URBANCLAP", "Personal Care"),
    # Fuel & transport
    ("HINDUSTAN PETROLEUM", "Fuel"), ("HPCL", "Fuel"), ("INDIAN OIL", "Fuel"), ("IOCL", "Fuel"),
    ("BHARAT PETROLEUM", "Fuel"), ("BPCL", "Fuel"), ("SHELL", "Fuel"), ("NAYARA", "Fuel"),
    ("FILLING STATION", "Fuel"), ("PETROL", "Fuel"),
    ("UBER", "Transport"), ("OLA", "Transport"), ("RAPIDO", "Transport"), ("NAMMA YATRI", "Transport"),
    ("METRO", "Transport"), ("BMTC", "Transport"), ("BMRCL", "Transport"), ("YULU", "Transport"),
    ("YULUBIKES", "Transport"), ("FASTAG", "Transport"), ("NHAI", "Transport"), ("PARKING", "Transport"),
    # Travel
    ("IBIBO", "Travel"), ("GOIBIBO", "Travel"), ("MAKEMYTRIP", "Travel"), ("MAKE MY TRIP", "Travel"),
    ("CLEARTRIP", "Travel"), ("EASEMYTRIP", "Travel"), ("IXIGO", "Travel"), ("IRCTC", "Travel"),
    ("INDIGO", "Travel"), ("INTERGLOBE", "Travel"), ("AIR INDIA", "Travel"), ("AKASA", "Travel"),
    ("SPICEJET", "Travel"), ("VISTARA", "Travel"), ("OYO", "Travel"), ("AIRBNB", "Travel"),
    ("BOOKING.COM", "Travel"), ("AGODA", "Travel"), ("REDBUS", "Travel"), ("TAJ HOTELS", "Travel"),
    # Bills
    ("AIRTEL", "Bills & Utilities"), ("JIO", "Bills & Utilities"), ("VODAFONE", "Bills & Utilities"),
    ("VI PREPAID", "Bills & Utilities"), ("BSNL", "Bills & Utilities"), ("ACT FIBERNET", "Bills & Utilities"),
    ("ELECTRICITY", "Bills & Utilities"), ("PSPCL", "Bills & Utilities"), ("BESCOM", "Bills & Utilities"),
    ("TATA POWER", "Bills & Utilities"), ("ADANI ELECTRICITY", "Bills & Utilities"),
    ("TATA PLAY", "Bills & Utilities"), ("DISH TV", "Bills & Utilities"), ("GAS", "Bills & Utilities"),
    ("INDANE", "Bills & Utilities"), ("WATER", "Bills & Utilities"), ("BBPS", "Bills & Utilities"),
    # Subscriptions & software
    ("NETFLIX", "Subscriptions & Software"), ("SPOTIFY", "Subscriptions & Software"),
    ("HOTSTAR", "Subscriptions & Software"), ("JIOCINEMA", "Subscriptions & Software"),
    ("PRIME VIDEO", "Subscriptions & Software"), ("AMAZON PRIME", "Subscriptions & Software"),
    ("YOUTUBE", "Subscriptions & Software"), ("GOOGLE PLAY", "Subscriptions & Software"),
    ("GOOGLE ONE", "Subscriptions & Software"), ("GOOGLE CLOUD", "Subscriptions & Software"),
    ("APPLE.COM", "Subscriptions & Software"), ("APPLE SERVICES", "Subscriptions & Software"),
    ("ITUNES", "Subscriptions & Software"), ("ANTHROPIC", "Subscriptions & Software"),
    ("CLAUDE.AI", "Subscriptions & Software"), ("OPENAI", "Subscriptions & Software"),
    ("CHATGPT", "Subscriptions & Software"), ("GITHUB", "Subscriptions & Software"),
    ("NOTION", "Subscriptions & Software"), ("FIGMA", "Subscriptions & Software"),
    ("CANVA", "Subscriptions & Software"), ("ADOBE", "Subscriptions & Software"),
    ("MICROSOFT", "Subscriptions & Software"), ("ZOOM.US", "Subscriptions & Software"),
    ("DROPBOX", "Subscriptions & Software"), ("LINKEDIN", "Subscriptions & Software"),
    ("CURSOR", "Subscriptions & Software"), ("VERCEL", "Subscriptions & Software"),
    ("AWS", "Subscriptions & Software"), ("DIGITALOCEAN", "Subscriptions & Software"),
    ("SONYLIV", "Subscriptions & Software"), ("ZEE5", "Subscriptions & Software"),
    # Entertainment
    ("BOOKMYSHOW", "Entertainment"), ("PVR", "Entertainment"), ("INOX", "Entertainment"),
    ("DISTRICT", "Entertainment"), ("STEAM", "Entertainment"), ("PLAYSTATION", "Entertainment"),
    # Health
    ("APOLLO", "Health & Medical"), ("PHARMEASY", "Health & Medical"), ("1MG", "Health & Medical"),
    ("NETMEDS", "Health & Medical"), ("PRACTO", "Health & Medical"), ("MEDPLUS", "Health & Medical"),
    ("HOSPITAL", "Health & Medical"), ("CLINIC", "Health & Medical"), ("PHARMACY", "Health & Medical"),
    ("CHEMIST", "Health & Medical"), ("DIAGNOSTIC", "Health & Medical"), ("CULT.FIT", "Health & Medical"),
    ("CULTFIT", "Health & Medical"),
    # Insurance
    ("STAR HEALTH", "Health Insurance"), ("NIVA BUPA", "Health Insurance"), ("CARE HEALTH", "Health Insurance"),
    ("HDFC ERGO", "Health Insurance"), ("ACKO", "Health Insurance"),
    ("LIC OF INDIA", "Life Insurance"), ("LIFE INSURANCE", "Life Insurance"), ("HDFC LIFE", "Life Insurance"),
    ("ICICI PRU", "Life Insurance"), ("MAX LIFE", "Life Insurance"), ("TATA AIA", "Life Insurance"),
    # Investments
    ("ZERODHA", "Investments"), ("GROWW", "Investments"), ("UPSTOX", "Investments"),
    ("INDIAN CLEARING CORP", "Investments"), ("ICCL", "Investments"), ("BSE LIMITED", "Investments"),
    ("NSE CLEARING", "Investments"), ("MUTUAL FUND", "Investments"), ("KUVERA", "Investments"),
    ("COIN BY ZERODHA", "Investments"), ("PPF", "Investments"), ("NPS TRUST", "Investments"),
    ("SMALLCASE", "Investments"), ("PAYTM MONEY", "Investments"), ("INDMONEY", "Investments"),
    # Fees & taxes
    ("MARKUP", "Fees & Charges"), ("CROSS CURRENCY", "Fees & Charges"), ("FOREIGN CURRENCY", "Fees & Charges"),
    ("DCC FEE", "Fees & Charges"), ("LATE PAYMENT", "Fees & Charges"), ("ANNUAL FEE", "Fees & Charges"),
    ("FINANCE CHARGE", "Fees & Charges"), ("SERVICE CHARGE", "Fees & Charges"), ("SMS CHARGE", "Fees & Charges"),
    ("IGST", "Fees & Charges"), ("CGST", "Fees & Charges"), ("SGST", "Fees & Charges"),
    ("GST ON", "Fees & Charges"), ("SURCHARGE", "Fees & Charges"), ("DEBIT CARD FEE", "Fees & Charges"),
    ("INCOME TAX", "Taxes"), ("TIN/NSDL", "Taxes"), ("CBDT", "Taxes"), ("ADVANCE TAX", "Taxes"),
    # Income
    ("INT.PD", "Interest"), ("INTEREST PAID", "Interest"), ("INT PAID", "Interest"),
    ("SB INTEREST", "Interest"), ("CREDIT INTEREST", "Interest"),
    ("DIVIDEND", "Dividends"), ("ACH C-", "Dividends"),
    ("CASHBACK", "Refunds & Cashback"), ("REVERSAL", "Refunds & Cashback"), ("REFUND", "Refunds & Cashback"),
    # Card bill payments, seen from the bank side and card side
    ("CREDIT CARD", "Credit Card Payment"), ("CC PAYMENT", "Credit Card Payment"),
    ("CRED CLUB", "Credit Card Payment"), ("CREDCLUB", "Credit Card Payment"),
    ("PAYMENT RECEIVED", "Credit Card Payment"), ("PAYMENT - THANK YOU", "Credit Card Payment"),
    ("THANK YOU FOR THE PAYMENT", "Credit Card Payment"), ("BILLDESK*KOTAK", "Credit Card Payment"),
    ("YES BANK CARD", "Credit Card Payment"), ("KOTAK CARD", "Credit Card Payment"),
    # Cash
    ("ATM WDL", "Cash Withdrawal"), ("ATM CASH", "Cash Withdrawal"), ("CASH WITHDRAWAL", "Cash Withdrawal"),
    ("NFS CASH", "Cash Withdrawal"),
    # Rent
    ("NOBROKER", "Rent & Housing"), ("RENT", "Rent & Housing"), ("SOCIETY MAINTENANCE", "Rent & Housing"),
]

# Payment aggregators: the real merchant is unknown, so they never auto-categorize.
AGGREGATORS = ["RAZORPAY", "PAYU", "CASHFREE", "BILLDESK", "CCAVENUE", "PAYTM", "PHONEPE",
               "EASEBUZZ", "JUSPAY", "INSTAMOJO", "PINE LABS"]


def seed_categories_and_rules(conn):
    for name, grp, kind, tax in CATEGORIES:
        conn.execute(
            "INSERT OR IGNORE INTO categories(name, grp, kind, tax_tag) VALUES (?,?,?,?)",
            (name, grp, kind, tax),
        )
    kinds = {c[0]: c[2] for c in CATEGORIES}
    for pattern, cat in MERCHANT_RULES:
        conn.execute(
            "INSERT OR IGNORE INTO rules(pattern, match_type, field, category, kind, priority, source) "
            "VALUES (?, 'contains', 'any', ?, ?, 10, 'seed')",
            (pattern, cat, kinds[cat]),
        )
