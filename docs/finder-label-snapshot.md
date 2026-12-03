# Labeling card snapshot

Jason was opening every posting because the labeling card clipped the description to one line and often hid pay. The card now shows a short snapshot so he can say yes or no without clicking through.

What appears, in label mode only (the regular Finder review deck is unchanged):

- **Pay.** Uses the stored salary when it is trustworthy. If the stored period looks wrong for a six-figure amount (for example a range stored as “hour” or “month”), the card shows the dollars and notes that the period is unclear, rather than saying “per hour.” It does not rewrite the stored field unless the posting itself states a clear unit. If salary is missing, the card extracts a range from the posting. When a posting lists different cities, Chicago or Illinois is preferred. If only other cities are listed, it says “Pay not listed for Chicago.” Otherwise, “Pay not listed.”
- **Experience required.** The stated minimum years, plus a level word from the title or requirements (entry-level, associate, senior, new grad) when the posting uses one. If neither appears, “Experience not listed.”
- **What the job does.** Two to four short bullets from a responsibilities / “what you’ll do” / about-the-role section. Not the whole posting.
- **Requirements.** Skills and tools from required vs preferred sections when the posting separates them, and a degree or major when one is named.

Extraction is deterministic (no model). It only repeats wording that is in the posting. Yes still records an eval label and does not start an application. Existing labels and the Chicago-only batch are left as they were.

The snapshot is built on the server from the full description, then sent to `http://127.0.0.1:3000/finder/label`.
