---
name: cronometer-food-logger
description: Log meals, snacks, and food items directly into Cronometer using the Cronometer MCP tools, check daily macro summaries, and edit or remove diary entries. Use whenever the user asks to log food, track a meal, add items to Cronometer or Chronometer, check daily calories or remaining macros, or fix/delete diary entries, even if they do not explicitly tag @Cronometer.
---
# Cronometer Food Logger

Log food directly into the user's Cronometer diary using the Cronometer MCP tools instead of only outputting manual macro estimates. Ensure accurate gram weights, handle casual portion descriptions cleanly, and report updated daily totals against targets.

## When to Use

- The user asks to log food, meals, snacks, drinks, or supplements to Cronometer (including common misspellings like "Chronometer")
- The user shares what they ate with an intent to track it, even without tagging `@Cronometer`
- The user asks to check their daily calories, macros, targets, or remaining intake
- The user wants to adjust, correct, or remove previously logged diary entries

## Steps

1. Resolve the target date and meal group.

   - Convert relative or partial dates (such as "today", "yesterday", or "the 15th") into `YYYY-MM-DD` format based on the current date.
   - Assign `meal_group` (`Breakfast`, `Lunch`, `Dinner`, `Snacks`, or `Uncategorized`) if specified or clearly implied; otherwise default to `Uncategorized`.

2. Search Cronometer for each food item using `search_foods`.

   - Use short, clean queries if an overly specific query returns no results (for example, search `"rice cakes"` instead of `"plain lightly salted rice cakes"`).
   - Prefer `NCCDB` or `USDA` entries for generic whole foods and standard homemade dishes because they include complete micronutrient profiles.
   - Prefer `CRDB` entries for branded packaged products.

3. Convert all portions into exact gram weights before logging.

   - Use exact gram weights whenever the user provides them.
   - For counts or volume units (scoops, pieces, cups, tablespoons), read the gram weight from the `measure_display` returned by `search_foods` (for example, `"1 scoop - 35g"` or `"1 cup - 244g"`) and multiply by the quantity.
   - For rough portions (such as "a large glass" or a scoop from a homemade multi-ingredient batch), pick a sensible standard gram estimate or closest composite database entry, and note the assumption clearly in your reply so the user can request tweaks.

4. Log the items using `log_meal` (for multiple foods) or `log_food` (for a single item).

   - Always pass `unit: "g"` with the computed gram weight in `amount` rather than relying on non-gram `measure_id` units. Some Cronometer MCP measure lookups default to `1.0g` per unit and silently under-log non-gram quantities.

5. Verify the logged entries.

   - Check the returned `grams` value for every logged item and inspect `daily_consumed` and `daily_remaining` to confirm the macro totals updated properly.
   - If any item logged with the wrong gram weight or wrong match, immediately remove its `entry_id` with `remove_diary_entries` and re-log the corrected entry.

6. Report a concise summary to the user.

   - Present a compact table of the logged entries (Cronometer food name, logged grams, and any portion assumptions).
   - Present the updated daily totals (Consumed, Daily Target, Remaining) for calories, protein, carbs, and fat pulled directly from the Cronometer response.
   - Briefly highlight any estimated weights so the user knows what can be adjusted.

## Gotchas

- Never stop at a manual macro table when the Cronometer MCP tools are available; always log directly to the diary unless the user explicitly asks for an estimate without logging.
- Non-gram units (`scoop`, `cup`, `regular`, `serving`) in `log_meal` or `log_food` can resolve as `1g` per unit in the API. Always convert to grams using `measure_display` and log with `unit: "g"`.
- If `search_foods` returns an empty list, broaden the query by dropping extra adjectives or brand words before giving up.
- Remember that `daily_consumed` includes any entries logged earlier that day, so clarify that the totals reflect the full day's diary.