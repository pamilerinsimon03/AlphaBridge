import sys
import os
sys.path.append(os.getcwd())
from src.intelligence_engine import _parse_llm_json

raw = """Is_Actionable: true
Rejection_Reason: ""
Opportunity_Type: "Testnet Participation for Potential Airdrop"
Expected_Payout: "QE points (convertible to future rewards)"
Category: "Crypto Airdrop / Testne
"""
print('Test 1:', _parse_llm_json(raw))

raw2 = """Is_Actionable: false
Rejection_Reason: "Not an opportunity"
Opportunity_Type: "Discussion"
"""
print('Test 2:', _parse_llm_json(raw2))

print('Test None:', _parse_llm_json(None))
