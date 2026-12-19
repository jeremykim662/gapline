"""The How Far tab: the "how far will price go?" model trading its own paper account.

feed.py    reads the forecasts the How Far project exported
rule.py    decides whether to trade, and works out how each trade ended
desk.py    plays the past hours one by one and keeps the paper account
routes.py  the web addresses the tab's page talks to
run.py     the one logged test of the rule over every hour
"""
