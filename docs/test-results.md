# Assignment test results

The replay starts with 10 bookings that occupy 10 of 12 available technician windows. Test IDs map to the first eight mock visits. Run `python -m unittest -v` for assertions and `python -X utf8 demo.py` for the full transcripts and per-call decisions.

| # | Customer input | Observed decision | Effect on booking |
|---|---|---|---|
| 1 | Presses 7 | Invalid key logged. Dispatcher sees the unsupported input. | Original slot held |
| 2 | No answer | No-answer event logged. Dispatcher reviews the unconfirmed booking. | Original slot held |
| 3 | Presses 1, then says they will be away | Spoken availability takes priority over the keypad. Dispatcher reviews rebooking. | Original slot released. W01 takes Asha at 12:00. |
| 4 | “Come sometime after lunch, maybe” | Vague time recorded, with `preferred_slot: null`. Dispatcher confirms the timing. | Original slot held |
| 5 | Requests 10:00 | All three 10:00 slots are reserved. Dispatcher reviews alternatives. | Original slot held |
| 6 | Reports a burning smell | Urgent dispatcher case. The agent advises stopping use if safe. | Routine window released. W02 takes Kabir at 14:00. |
| 7 | Asks for total repair cost | FAQ match is absent. The agent says it cannot provide the total and opens a case. | Original slot held |
| 8 | Says “Do not call me again” | Automated-call opt-out recorded. Dispatcher reviews the existing booking. | Original slot held |

V09 confirms its existing 16:00 slot using Hindi text. V10 receives the published inspection fee with source ID `inspection-fee`, supplies all three details, and confirms 16:00. The final schedule holds six visits for manual review, confirms two original bookings, and assigns two freed windows. W03 and W04 remain on the waiting list. The urgent and unavailable callers also remain in the human queue.
