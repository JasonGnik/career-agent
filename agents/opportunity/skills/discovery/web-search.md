# Indexed web search
Tavily returns public indexed results. Domain and date filters are source hints;
they are not the job board's salary, experience, location, or availability filters.
Phrase queries using the role and a useful location/workplace cue. No fixed query
recipe is required. Google operators may not behave identically here.
For the web source, read_postings fetches selected pages through Tavily Extract. A blocked page
is reported as unreadable; it is not silently accepted or retried indefinitely.
For linkedin_browser, the same tools use the dedicated signed-in browser worker.
The worker applies job-board filters, serializes navigation, caches observed pages,
and pauses on challenges. It cannot apply, message, or navigate to arbitrary profiles.
