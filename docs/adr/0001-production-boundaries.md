# ADR 1 • Durable production and offline development

Accepted. Use Temporal as the production coordinator. n8n handles triggers. SQLite and a sequential command line runner give an individual operator a credential-free development path. The same stage functions generate media in both paths. Serialize edits by project version, give each revision a distinct media prefix and keep publication jobs separate per destination. A failed publication can then be retried without regenerating a movie. Reconcile ambiguous paid submissions before another charge.

Local narration uses CMU Flite, synthesized from authored sentences with measured audio lengths. One versioned Remotion template interprets scene data and FFmpeg performs the final mix and packaging. Offline mock content is identified in every manifest. Factual production must have evidence or reach editorial review. Revisit local storage when distributing workers across hosts.
