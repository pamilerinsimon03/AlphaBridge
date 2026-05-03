import yaml

raw = """Is_Actionable: true
Rejection_Reason: ""
Opportunity_Type: "Testnet Participation for Potential Airdrop"
Expected_Payout: "QE points (convertible to future rewards)"
Category: "Crypto Airdrop / Testne
"""
try:
    print('raw loads:', yaml.safe_load(raw))
except Exception as e:
    print('raw loads err:', e)

raw2 = """Is_Actionable: false
Rejection_Reason: "Not an opportunity"
Opportunity_Type: "Discussion"
"""
print('raw2 loads:', yaml.safe_load(raw2))

try:
    print('raw with braces:', yaml.safe_load('{' + raw + '}'))
except Exception as e:
    print('raw with braces err:', e)
