# CryptoCane v2: Guided Onboarding by Experience Level

**Status:** planned for after v1 passes its "done" bar. Not part of v1.
**Suggested location in repo:** `.planning/v2/guided-onboarding.md`

## 1. Goal

When someone joins, ask a few questions, then adapt what they see:

| Level | What they get |
|---|---|
| Beginner | Signals plus a step-by-step walkthrough for their exchange, a glossary, and practice mode first |
| Some experience | Signals plus short tips (position size, stop-loss, fees) |
| Experienced | Signals only |

## 2. Onboarding questions (keep to 3-4)

1. How much trading experience do you have? (New / Some / Experienced)
2. Which exchange do you use? (Bybit / OKX / Binance)
3. App or website?
4. Optional: how much could you afford to lose without it hurting you?

Notes:
- Answers are self-reported and can't be verified. Use them to personalize, not to prove anything.
- Let users change their level any time in settings.
- Default to the Beginner view if they skip the question.

## 3. What a signal must contain (v1 doesn't store all of this)

For anyone to act on a signal, it needs:
- coin pair and direction (buy/sell)
- entry price or zone
- stop-loss and take-profit levels
- suggested risk (percent of their account)
- expiry ("valid until" time), because a stale signal is dangerous
- plain-language reason (from the rule trace v1 already stores)

**Action:** add these fields to the signal schema when v2 starts, not before.

## 4. Beginner walkthrough

For each exchange (Bybit, OKX, Binance) and each of app and website:
1. Where to find the trading pair
2. Spot vs. futures (beginners: **spot only**, no leverage)
3. How to place a limit order
4. How to set stop-loss and take-profit
5. How to check the fee before confirming
6. What to do when the signal expires

Rules for the content:
- Write steps as **text with the menu names**, not screenshots. Screenshots go out of date every time an exchange redesigns its app.
- Date-stamp each guide and re-check it every few months.
- Have a real beginner follow the guide on a phone and note where they get stuck.

## 5. Beginner safeguards

- **Practice first.** Start in paper-trading mode inside CryptoCane, and point to each exchange's demo or testnet mode if available (check current availability).
- Cap the suggested size (e.g. 1% of the account at risk per trade).
- Spot only until the user chooses otherwise, with a warning screen.
- Show losing signals and drawdowns in the results, not just winners.
- Plain-language warnings: you can lose all of what you put in, signals are not guaranteed, never trade money you need.

## 6. Honesty and legal

- Onboarding makes the product better for beginners. It does **not** remove responsibility. Honest messaging does.
- No profit promises anywhere, including marketing and the onboarding text.
- Terms of service and a risk disclaimer the user must accept, with a saved record of acceptance (timestamp and version).
- Check financial-advice and crypto rules in Ghana and in the countries of your users before charging. Selling signals to beginners is more likely to attract attention than selling a tool to experienced traders.

## 7. Open questions for later

- Do beginners get fewer or different signals (e.g. only higher-timeframe ones)?
- Is there a short "how trading works" lesson, or only the exchange walkthrough?
- How will walkthrough accuracy be maintained over time?
- What happens when a user's level and behavior don't match (e.g. a "pro" who keeps using oversized trades)?
