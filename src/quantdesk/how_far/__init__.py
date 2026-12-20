"""The How Far tab: the "how far will price go?" model trading its own paper account.

feed.py      reads the forecasts the How Far project exported
straddle.py  the trade: two options that pay if the market moves far enough, up or down
desk.py      plays the past hours one by one and keeps the paper account
routes.py    the web addresses the tab's page talks to

The first version guessed a direction instead. It lost, and is kept here as the record of that test:
rule.py      the direction rule
run.py       its one logged test
"""
