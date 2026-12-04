"""Whole-ledger invariants: SQL checks that must return 0 on any healthy BukkaPay database.

Used by tests/test_zz_ledger_invariants.py (after the whole suite) and by scripts/check_ledger_invariants.py
(read-only, safe against a production replica)."""

INVARIANTS = {
    "entry unbalanced in a currency": """
        SELECT count(*) FROM (SELECT entry_id, currency FROM journal_lines GROUP BY 1, 2
                              HAVING sum(debit) <> sum(credit)) x""",
    "line with both/neither side or a negative amount": """
        SELECT count(*) FROM journal_lines
        WHERE (debit > 0 AND credit > 0) OR (debit = 0 AND credit = 0) OR debit < 0 OR credit < 0""",
    "line currency differs from its account": """
        SELECT count(*) FROM journal_lines l JOIN ledger_accounts a ON a.id = l.account_id
        WHERE a.currency <> l.currency""",
    "stored account balance differs from its lines": """
        SELECT count(*) FROM ledger_accounts a
        LEFT JOIN (SELECT account_id, sum(debit) d, sum(credit) c FROM journal_lines GROUP BY 1) s
               ON s.account_id = a.id
        WHERE a.balance <> CASE WHEN a.type IN ('asset', 'expense') THEN coalesce(s.d, 0) - coalesce(s.c, 0)
                                ELSE coalesce(s.c, 0) - coalesce(s.d, 0) END""",
    "negative balance on an account that must not go negative": """
        SELECT count(*) FROM ledger_accounts WHERE balance < 0 AND NOT allow_negative""",
    "wallet balance differs from its ledger account": """
        SELECT count(*) FROM wallet_cards w JOIN ledger_accounts a ON a.wallet_card_id = w.id
        WHERE w.balance <> a.balance""",
    "entry with fewer than two lines": """
        SELECT count(*) FROM journal_entries e
        WHERE (SELECT count(*) FROM journal_lines l WHERE l.entry_id = e.id) < 2""",
    "reversal of a missing entry": """
        SELECT count(*) FROM journal_entries e WHERE reverses_entry_id IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM journal_entries o WHERE o.id = e.reverses_entry_id)""",
    "entry reversed more than once": """
        SELECT count(*) FROM (SELECT reverses_entry_id FROM journal_entries WHERE reverses_entry_id IS NOT NULL
                              GROUP BY 1 HAVING count(*) > 1) x""",
    "two funding requests credited by one entry": """
        SELECT count(*) FROM (SELECT journal_entry_id FROM funding_requests WHERE journal_entry_id IS NOT NULL
                              GROUP BY 1 HAVING count(*) > 1) x""",
    "completed funding request without its ledger entry": """
        SELECT count(*) FROM funding_requests WHERE status = 'completed' AND journal_entry_id IS NULL
        AND purpose = 'wallet_topup'""",
    "books don't balance per currency (A + E <> L + Eq + R)": """
        SELECT count(*) FROM (SELECT currency FROM ledger_accounts GROUP BY 1
            HAVING sum(CASE WHEN type IN ('asset', 'expense') THEN balance ELSE -balance END) <> 0) x""",
    "amount with more than 2 decimals": """
        SELECT count(*) FROM journal_lines WHERE debit <> round(debit, 2) OR credit <> round(credit, 2)""",
}
