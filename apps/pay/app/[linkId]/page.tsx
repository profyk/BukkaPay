"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { notFound, useParams, useSearchParams } from "next/navigation";
import { API, APP, ApiError, api, isId, money, newAttemptKey, safeRedirect, type Campaign, type PaymentLink } from "@/lib/api";
import { Bank, Bolt, Check, Doc, Lock, Shield, Wallet } from "@/lib/icons";

type Load = { state: "loading" } | { state: "error"; message: string; gone?: boolean } | { state: "ready"; link: PaymentLink };
type Method = "wallet" | "bank" | "card" | "paynow";
type PaynowStart = { reference: string; redirectUrl: string | null; instructions?: string | null; needsOtp?: boolean;
  innbucks?: { code: string; expires: string | null; deepLink: string } };
const WALLET_CURRENCIES = ["ZAR", "BWP", "USD"];

const RETURN: Record<string, { cls: string; text: string }> = {
  pending: { cls: "warn", text: "Your bank is still confirming the payment. This page updates by itself." },
  review: { cls: "warn", text: "We received your payment and are confirming the amount." },
  failed: { cls: "bad", text: "The payment wasn't completed and no money was taken. You can try again." },
  cancelled: { cls: "bad", text: "You cancelled at your bank. No money was taken." },
  error: { cls: "bad", text: "Something went wrong at the bank. No money was taken. Please try again." },
};

const initials = (s: string) => s.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") || "B";
const cleanAmount = (t: string) => t.replace(/[^0-9.]/g, "").replace(/(\..*)\./g, "$1").replace(/^(\d*\.\d{0,2}).*$/, "$1");

export default function PayLink() {
  const { linkId } = useParams<{ linkId: string }>();
  const search = useSearchParams();
  if (!isId(String(linkId))) notFound();

  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [method, setMethod] = useState<Method>("wallet");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [checkout, setCheckout] = useState<{ reference: string; mode: string } | null>(null);
  const [cardPaid, setCardPaid] = useState(false);
  // Same key for repeats of one payment attempt (double tap / retry); a new one after an error.
  const attempt = useRef<string | null>(null);
  const attemptKey = () => (attempt.current ??= newAttemptKey());
  // Paynow (Zimbabwe): EcoCash / OneMoney / InnBucks / O'mari on the payer's phone, or Paynow's card page.
  const [pnMethod, setPnMethod] = useState("ecocash");
  const [phone, setPhone] = useState("");
  const [pn, setPn] = useState<PaynowStart | null>(null);
  const [pnStatus, setPnStatus] = useState<string>("");
  const [otp, setOtp] = useState("");
  const pnReturn = search.get("paynow");
  const returned = search.get("status");
  const returnRef = search.get("ref");

  const fetchLink = useCallback(async () => {
    try {
      setLoad({ state: "ready", link: await api<PaymentLink>("GET", `/api/payment-links/${linkId}`) });
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      setLoad({ state: "error", gone: status === 404, message: status === 404 ? "This payment link doesn't exist or was deleted." : (e as Error).message });
    }
  }, [linkId]);
  useEffect(() => { fetchLink(); }, [fetchLink]);
  useEffect(() => { if (pnReturn && /^PNL-[0-9A-F]{12}$/.test(pnReturn)) setPn({ reference: pnReturn, redirectUrl: null }); }, [pnReturn]);
  // Back from the card company's page (Stitch / DPO Pay): ask the API, which confirms with the acquirer.
  const cardReturn = search.get("checkout");
  const [cardStatus, setCardStatus] = useState<string | null>(null);
  useEffect(() => {
    if (!cardReturn || !/^CHK-[0-9A-F]{12}$/.test(cardReturn) || (cardStatus && cardStatus !== "pending")) return;
    const check = async () => {
      try {
        const r = await api<{ status: string }>("GET", `/api/payment-links/${linkId}/checkout/${cardReturn}`);
        setCardStatus(r.status);
        if (r.status === "completed") { setCardPaid(true); fetchLink(); }
        if (r.status === "failed") setError("The card payment didn't go through. No money was taken. You can try again.");
      } catch { /* keep waiting */ }
    };
    check();
    const t = setInterval(check, 4000);
    return () => clearInterval(t);
  }, [cardReturn, cardStatus, linkId, fetchLink]);
  useEffect(() => {
    if (!pn || (pnStatus && pnStatus !== "pending")) return;
    const check = async () => {
      try {
        const r = await api<{ status: string }>("GET", `/api/paynow/${pn.reference}`);
        setPnStatus(r.status);
        if (r.status === "completed") { setCardPaid(true); fetchLink(); }
      } catch { /* keep waiting */ }
    };
    check();
    const t = setInterval(check, 4000);
    return () => clearInterval(t);
  }, [pn, pnStatus, fetchLink]);
  useEffect(() => {
    if (returned !== "pending") return;
    const t = setInterval(fetchLink, 5000);
    return () => clearInterval(t);
  }, [returned, fetchLink]);

  const view = useMemo(() => {
    if (load.state !== "ready") return null;
    const l = load.link;
    const total = Number(l.amount);
    const paid = Number(l.amountPaid || 0);
    const remaining = Math.max(0, l.remainingBalance != null ? Number(l.remainingBalance) : total - paid);
    const expired = !!l.expiresAt && new Date(l.expiresAt).getTime() < Date.now();
    const closed = l.status === "paid" || l.status === "cancelled" || expired || remaining <= 0;
    const min = l.allowPartialPayment ? Math.min(remaining, Number(l.minimumPayment || 0) || 1) : remaining;
    const campaign = l.campaign || null;
    return { l, total, paid, remaining, expired, closed: closed || (!!campaign && !campaign.open), min, campaign, bankOk: l.currency === "ZAR",
             walletOk: WALLET_CURRENCIES.includes(l.currency), cardOk: !!l.cardCheckout };
  }, [load]);

  useEffect(() => { if (view && !amount && !view.campaign) setAmount(view.remaining.toFixed(2)); }, [view]);
  useEffect(() => {
    const ms = view?.l.paynow?.methods;
    if (ms?.length && !ms.some((m) => m.value === pnMethod)) setPnMethod(ms[0].value);
  }, [view, pnMethod]);

  if (load.state === "loading") return <><div className="skeleton" aria-hidden="true" /><div className="spinner" role="status" aria-label="Loading" /></>;
  if (load.state === "error") {
    return (
      <div className="card hero">
        <h1 style={{ margin: "0 0 8px", fontSize: 22 }}>{load.gone ? "Link not found" : "Couldn't load this payment"}</h1>
        <p className="muted">{load.message}</p>
        {!load.gone && <button className="btn primary" onClick={fetchLink}>Try again</button>}
      </div>
    );
  }
  const { l, total, paid, remaining, expired, closed, min, campaign, bankOk, walletOk, cardOk } = view!;
  // Payers abroad (GBP, EUR…) can't hold a BukkaPay wallet in that currency: card is their way to pay.
  const shown: Method = !walletOk && cardOk && method === "wallet" ? "card" : method;
  const pay = Number(amount || 0);
  const amountOk = l.allowPartialPayment ? pay >= min - 0.001 && pay <= remaining + 0.001 : Math.abs(pay - remaining) < 0.005;
  const payee = campaign ? campaign.organiser.name : l.businessName || l.senderName || "BukkaPay user";
  const logo = l.businessLogo && /^(https:\/\/|data:image\/(png|jpe?g|webp|gif);)/.test(l.businessLogo) ? l.businessLogo : null;
  const fullyPaid = l.status === "paid" || remaining <= 0;
  const justPaid = returned === "completed" || returned === "paid";

  const payByBank = async () => {
    setError("");
    if (name.trim().length < 2) { setError("Please enter your name as it appears on your bank account."); return; }
    if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { setError("That email address doesn't look right."); return; }
    if (!amountOk) { setError(campaign ? `Enter an amount of at least ${money(l.currency, min)}.` : l.allowPartialPayment ? `Enter between ${money(l.currency, min)} and ${money(l.currency, remaining)}.` : "Enter the full amount."); return; }
    setBusy(true);
    try {
      const r = await api<{ paymentUrl: string }>("POST", `/api/payment-links/${l.id}/pay-stitch`, {
        payerName: name.trim().slice(0, 120), payerEmail: email.trim() || undefined, amount: pay.toFixed(2),
      }, attemptKey());
      safeRedirect(r.paymentUrl);
    } catch (e) {
      attempt.current = null;
      setError((e as Error).message);
      setBusy(false);
    }
  };

  const payByCard = async () => {
    setError("");
    if (name.trim().length < 2) { setError("Please enter your name."); return; }
    if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { setError("That email address doesn't look right."); return; }
    if (!amountOk) { setError(campaign ? `Enter an amount of at least ${money(l.currency, min)}.` : l.allowPartialPayment ? `Enter between ${money(l.currency, min)} and ${money(l.currency, remaining)}.` : "Enter the full amount."); return; }
    setBusy(true);
    try {
      const r = await api<{ reference: string; mode: string; redirectUrl: string | null }>("POST", `/api/payment-links/${l.id}/checkout`, {
        payerName: name.trim().slice(0, 120), payerEmail: email.trim() || undefined, amount: pay.toFixed(2),
      }, attemptKey());
      if (r.redirectUrl) { safeRedirect(r.redirectUrl); return; }
      setCheckout({ reference: r.reference, mode: r.mode });
    } catch (e) { attempt.current = null; setError((e as Error).message); }
    setBusy(false);
  };
  const payByPaynow = async () => {
    setError("");
    const mobile = pnMethod !== "web";
    if (name.trim().length < 2) { setError("Please enter your name."); return; }
    if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { setError("That email address doesn't look right."); return; }
    if (mobile && phone.replace(/\D/g, "").length < 9) { setError("Enter the mobile number you'll pay from, e.g. 0771234567."); return; }
    if (!amountOk) { setError(campaign ? `Enter an amount of at least ${money(l.currency, min)}.` : l.allowPartialPayment ? `Enter between ${money(l.currency, min)} and ${money(l.currency, remaining)}.` : "Enter the full amount."); return; }
    setBusy(true);
    try {
      const r = await api<PaynowStart>("POST", `/api/payment-links/${l.id}/pay-paynow`, {
        method: pnMethod, amount: (l.allowPartialPayment ? pay : remaining).toFixed(2), phone: mobile ? phone : undefined,
        payerName: name.trim().slice(0, 120), payerEmail: email.trim() || undefined,
      }, attemptKey());
      if (r.redirectUrl) { safeRedirect(r.redirectUrl); return; }
      setPnStatus("pending");
      setPn(r);
    } catch (e) {
      attempt.current = null;
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const sendOtp = async () => {
    if (!pn) return;
    setError("");
    setBusy(true);
    try {
      await api("POST", `/api/paynow/${pn.reference}/otp`, { otp });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const simulateCard = async (paidOk: boolean) => {
    if (!checkout) return;
    setBusy(true); setError("");
    try {
      const r = await api<{ status: string }>("POST", `/api/dev/payment-links/checkout/${checkout.reference}/simulate?paid=${paidOk}`);
      if (r.status === "completed") { setCardPaid(true); fetchLink(); }
      else setError("The card payment was declined. No money was taken. You can try again.");
      setCheckout(null);
    } catch (e) { setError((e as Error).message); }
    setBusy(false);
  };

  // ── Paid: a receipt, not a form ──────────────────────────
  if (justPaid || cardPaid || (fullyPaid && returned)) {
    return (
      <section className="card receipt" aria-live="polite">
        <div className="tick"><Check size={34} /></div>
        <h1 style={{ margin: "0 0 4px", fontSize: 24 }}>Payment sent</h1>
        <p className="muted" style={{ margin: 0 }}>to {payee}</p>
        <div style={{ textAlign: "left", marginTop: 18 }}>
          <div className="row total"><span className="k">Amount</span><span className="v">{money(l.currency, returned ? pay || paid : paid)}</span></div>
          {l.description && <div className="row"><span className="k">For</span><span className="v">{l.description}</span></div>}
          {returnRef && <div className="row"><span className="k">Reference</span><span className="v" style={{ fontFamily: "ui-monospace, monospace" }}>{returnRef}</span></div>}
          <div className="row"><span className="k">Date</span><span className="v">{new Date().toLocaleString()}</span></div>
        </div>
        <p className="hint">Keep this page or a screenshot as your proof of payment. {payee} has been notified.</p>
        <a className="btn ghost" href="https://bukkapay.com" rel="noopener">Get BukkaPay: send money free</a>
      </section>
    );
  }

  return (
    <>
      {returned && RETURN[returned] && <div className={`notice ${RETURN[returned].cls}`} role="status">{RETURN[returned].text}</div>}

      {campaign ? <CampaignHero c={campaign} /> : (
      <section className="payhero" aria-label="Payment request">
        <div className="payee">
          <div className="avatar">{logo ? <img src={logo} alt="" /> : initials(payee)}</div>
          <div>
            <div className="payee-name">{payee}</div>
            <div className="payee-sub">{l.businessName ? "Business on BukkaPay" : "is requesting a payment"}</div>
          </div>
        </div>
        <p className="big">{money(l.currency, closed ? total : remaining)} <small>{l.currency}</small></p>
        {l.description && <p className="for">{l.description}</p>}
        <div className="chips">
          {fullyPaid ? <span className="chip"><Check size={12} /> Paid in full</span>
            : l.status === "cancelled" ? <span className="chip">Cancelled</span>
            : expired ? <span className="chip">Expired</span>
            : paid > 0 ? <span className="chip">{money(l.currency, paid)} of {money(l.currency, total)} paid</span>
            : <span className="chip"><Lock size={12} /> Secure request</span>}
          {l.expiresAt && !closed && <span className="chip">Due {new Date(l.expiresAt).toLocaleDateString()}</span>}
        </div>
        {paid > 0 && !fullyPaid && <div className="progress" aria-hidden="true"><span style={{ width: `${Math.min(100, (paid / total) * 100)}%` }} /></div>}
      </section>
      )}

      {campaign && !campaign.open && (
        <div className={`notice ${campaign.suspended ? "bad" : "warn"}`} role="status">
          {campaign.suspended ? "BukkaPay has suspended this campaign. It can't take contributions." : "This campaign has ended and no longer takes contributions."}
        </div>
      )}

      {!closed && (
        <div className="trust" aria-label="Security">
          <div><Shield size={18} />Licensed partners</div>
          <div><Lock size={18} />Encrypted end to end</div>
          <div><Bolt size={18} />Instant confirmation</div>
        </div>
      )}

      {l.invoice && (
        <section className="card" aria-label="Invoice">
          <h2>Invoice · {l.invoice.customerName}</h2>
          {(l.invoice.items || []).map((it, i) => (
            <div className="row" key={i}>
              <span className="k">{it.description || it.name || "Item"}{it.quantity && it.quantity > 1 ? ` × ${it.quantity}` : ""}</span>
              <span className="v">{money(l.currency, it.amount ?? (Number(it.unitPrice ?? it.price ?? 0) * (it.quantity || 1)))}</span>
            </div>
          ))}
          <div className="row total"><span className="k">Total</span><span className="v">{money(l.currency, l.invoice.totalAmount)}</span></div>
          {l.invoice.dueDate && <div className="row"><span className="k">Due</span><span className="v">{new Date(l.invoice.dueDate).toLocaleDateString()}</span></div>}
          {l.invoice.notes && <p className="hint">{l.invoice.notes}</p>}
          <a className="btn ghost" href={`${API}/api/payment-links/${l.id}/invoice/pdf`} rel="noopener noreferrer"><Doc size={18} /> Download invoice PDF</a>
        </section>
      )}

      {!closed && (
        <section className="card" aria-label="Pay">
          {campaign ? (
            <>
              <h2>How much would you like to give?</h2>
              <div className="amountin">
                <span>{l.currency === "ZAR" ? "R" : l.currency}</span>
                <input id="amount" aria-label={`Amount in ${l.currency}`} inputMode="decimal" value={amount} autoComplete="off"
                  placeholder="0.00" onChange={(e) => setAmount(cleanAmount(e.target.value))} />
              </div>
              <div className="quick">
                {[10, 20, 50, 100].map((v) => (
                  <button key={v} type="button" onClick={() => setAmount(v.toFixed(2))}>{money(l.currency, v)}</button>
                ))}
              </div>
              <p className="hint">Any amount from {money(l.currency, Number(campaign.minimum))}. BukkaPay keeps a {Number(campaign.feePercent)}% service fee; the rest goes to {campaign.organiser.name}.</p>
            </>
          ) : l.allowPartialPayment && (
            <>
              <h2>How much are you paying?</h2>
              <div className="amountin">
                <span>{l.currency === "ZAR" ? "R" : l.currency}</span>
                <input id="amount" aria-label={`Amount in ${l.currency}`} inputMode="decimal" value={amount} autoComplete="off"
                  onChange={(e) => setAmount(cleanAmount(e.target.value))} />
              </div>
              <div className="quick">
                {[remaining, remaining / 2, min].filter((v, i, a) => v >= min && a.indexOf(v) === i).slice(0, 3).map((v) => (
                  <button key={v} type="button" onClick={() => setAmount(v.toFixed(2))}>
                    {v === remaining ? "Full amount" : money(l.currency, v)}
                  </button>
                ))}
              </div>
              <p className="hint">Minimum {money(l.currency, min)} · up to {money(l.currency, remaining)}</p>
            </>
          )}

          <h2 style={{ marginTop: l.allowPartialPayment ? 18 : 0 }}>{campaign ? "Give with" : "Pay with"}</h2>
          <div className="methods" role="radiogroup" aria-label="Payment method">
            {walletOk && (
              <button type="button" className="method" role="radio" aria-checked={shown === "wallet"} onClick={() => setMethod("wallet")}>
                <span className="ic"><Wallet size={20} /></span>
                <span><b>BukkaPay wallet</b><span>Instant · confirm in the app with your PIN</span></span>
                <span className="tag">FREE</span>
              </button>
            )}
            {cardOk && (
              <button type="button" className="method" role="radio" aria-checked={shown === "card"} onClick={() => setMethod("card")}>
                <span className="ic"><Lock size={20} /></span>
                <span><b>Debit or credit card</b><span>Visa or Mastercard · pay in {l.currency}</span></span>
              </button>
            )}
            {l.paynow && (
              <button type="button" className="method" role="radio" aria-checked={shown === "paynow"} onClick={() => setMethod("paynow")}>
                <span className="ic"><Bolt size={20} /></span>
                <span><b>EcoCash, OneMoney, InnBucks, O&apos;mari or card</b><span>Zimbabwe · through Paynow</span></span>
              </button>
            )}
            {bankOk && (
              <button type="button" className="method" role="radio" aria-checked={shown === "bank"} onClick={() => setMethod("bank")}>
                <span className="ic"><Bank size={20} /></span>
                <span><b>Bank account</b><span>Instant EFT · approve in your banking app</span></span>
              </button>
            )}
          </div>

          {!walletOk && !cardOk && !bankOk && !l.paynow && (
            <div className="notice warn" role="status">Paying in {l.currency} by card is switching on soon. Ask {payee} for another way to pay for now.</div>
          )}
          {shown === "paynow" && l.paynow ? (
            pn ? (
              <div className={`notice ${pnStatus === "failed" ? "bad" : "warn"}`} role="status" style={{ marginTop: 6 }}>
                {pnStatus === "failed" ? <p style={{ margin: 0 }}>The payment wasn&apos;t completed. No money was taken by BukkaPay. You can try again.</p>
                  : pnStatus === "review" ? <p style={{ margin: 0 }}>We received a payment and are checking it. You don&apos;t need to pay again; we&apos;ll be in touch if anything is needed.</p>
                  : pn.innbucks ? (
                    <>
                      <p style={{ margin: "0 0 8px" }}><b>Pay in your InnBucks app</b> with this code{pn.innbucks.expires ? ` (valid until ${pn.innbucks.expires})` : ""}:</p>
                      <p style={{ fontSize: 28, fontWeight: 800, letterSpacing: 3, margin: "0 0 10px", fontFamily: "ui-monospace, monospace" }}>{pn.innbucks.code}</p>
                      <a className="btn primary" href={pn.innbucks.deepLink}>Open InnBucks</a>
                    </>
                  ) : pn.needsOtp ? (
                    <>
                      <p style={{ margin: "0 0 8px" }}><b>Enter the code O&apos;mari sent you</b> to approve the payment.</p>
                      <input aria-label="O'mari code" inputMode="numeric" value={otp} maxLength={8} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))} />
                      <button className="btn primary" onClick={sendOtp} disabled={busy || otp.length < 4}>{busy ? "Sending…" : "Approve payment"}</button>
                    </>
                  ) : (
                    <p style={{ margin: 0 }}><b>Check your phone.</b> {pn.instructions || "Approve the payment request with your mobile money PIN."} This page updates by itself.</p>
                  )}
                {error && <div className="notice bad" role="alert" style={{ marginTop: 10 }}>{error}</div>}
                {(pnStatus === "pending" || !pnStatus) && <p className="hint" style={{ marginBottom: 0 }}>Waiting for Paynow to confirm…</p>}
                {pnStatus === "failed" && <button className="btn" style={{ marginTop: 8 }} onClick={() => { attempt.current = null; setPn(null); setPnStatus(""); }}>Try again</button>}
              </div>
            ) : (
            <>
              <label>Pay with</label>
              <div className="quick" role="radiogroup" aria-label="Paynow method">
                {l.paynow.methods.map((m) => (
                  <button key={m.value} type="button" role="radio" aria-checked={pnMethod === m.value}
                    style={pnMethod === m.value ? { borderColor: "#7C3AED", color: "#7C3AED", fontWeight: 700 } : undefined}
                    onClick={() => setPnMethod(m.value)}>{m.label}</button>
                ))}
              </div>
              {pnMethod !== "web" && (
                <>
                  <label htmlFor="pphone">Mobile number you&apos;ll pay from</label>
                  <input id="pphone" inputMode="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="0771234567" autoComplete="tel" maxLength={16} />
                </>
              )}
              <label htmlFor="pname">Your name</label>
              <input id="pname" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={120} />
              <label htmlFor="pemail">Email {pnMethod !== "web" ? "" : <span style={{ fontWeight: 500 }}>(optional)</span>}</label>
              <input id="pemail" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" maxLength={200} />
              {l.paynow.test && <div className="notice warn" role="status" style={{ marginTop: 10 }}>Paynow test mode: no real money moves.</div>}
              {error && <div className="notice bad" role="alert" style={{ marginTop: 14 }}>{error}</div>}
              <button className="btn primary" onClick={payByPaynow} disabled={busy}>
                <Lock size={18} /> {busy ? "Contacting Paynow…" : `${campaign ? "Give" : "Pay"} ${money(l.currency, l.allowPartialPayment ? pay : remaining)}${pnMethod === "web" ? " by card" : ""}`}
              </button>
              <p className="hint center">Processed by Paynow, a licensed Zimbabwe payment service provider. BukkaPay never sees your PIN or card number.</p>
            </>
            )
          ) : shown === "card" ? (
            checkout ? (
              <div className="notice warn" role="status" style={{ marginTop: 6 }}>
                <p style={{ margin: "0 0 10px" }}><b>Test mode.</b> No real card is charged on this environment. Choose the result to simulate:</p>
                <button className="btn primary" onClick={() => simulateCard(true)} disabled={busy}>Simulate successful payment</button>
                <button className="btn" style={{ marginTop: 8 }} onClick={() => simulateCard(false)} disabled={busy}>Simulate declined card</button>
              </div>
            ) : (
            <>
              <label htmlFor="cname">Your name</label>
              <input id="cname" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={120} />
              <label htmlFor="cemail">Email for your receipt <span style={{ fontWeight: 500 }}>(optional)</span></label>
              <input id="cemail" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" maxLength={200} />
              {error && <div className="notice bad" role="alert" style={{ marginTop: 14 }}>{error}</div>}
              <button className="btn primary" onClick={payByCard} disabled={busy}>
                <Lock size={18} /> {busy ? "Opening secure checkout…" : `Pay ${money(l.currency, l.allowPartialPayment ? pay : remaining)} by card`}
              </button>
              <p className="hint center">You enter your card on our card partner's secure page. BukkaPay never sees your card number.</p>
            </>
            )
          ) : shown === "wallet" ? (
            <>
              {campaign && !amountOk ? (
                <button className="btn primary" type="button" onClick={() => setError(`Enter an amount of at least ${money(l.currency, min)}.`)}>
                  <Wallet size={18} /> Give with BukkaPay
                </button>
              ) : (
              <a className="btn primary" rel="noopener"
                href={`${APP}/pay-link?linkId=${encodeURIComponent(l.id)}${l.allowPartialPayment && amountOk ? `&amount=${pay.toFixed(2)}` : ""}`}>
                <Wallet size={18} /> {campaign ? "Give" : "Pay"} {money(l.currency, l.allowPartialPayment ? pay : remaining)} with BukkaPay
              </a>
              )}
              {campaign && error && <div className="notice bad" role="alert" style={{ marginTop: 10 }}>{error}</div>}
              <p className="hint center">No account yet? You can create one in a minute. Sending between BukkaPay wallets is always free.</p>
            </>
          ) : (
            <>
              <label htmlFor="name">Your name</label>
              <input id="name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" maxLength={120} />
              <label htmlFor="email">Email for your receipt <span style={{ fontWeight: 500 }}>(optional)</span></label>
              <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" maxLength={200} />
              {error && <div className="notice bad" role="alert" style={{ marginTop: 14 }}>{error}</div>}
              <button className="btn primary" onClick={payByBank} disabled={busy}>
                <Lock size={18} /> {busy ? "Opening your bank…" : `Pay ${money(l.currency, l.allowPartialPayment ? pay : remaining)} securely`}
              </button>
              <p className="hint center">Powered by Stitch. You approve the payment inside your own bank. BukkaPay never sees your banking login.</p>
            </>
          )}
        </section>
      )}

      <p className="center">
        <a className="report" rel="noopener"
          href={`https://bukkapay.com/contact?topic=report-link&ref=${encodeURIComponent(l.id)}`}>Don't recognise this request? Report it</a>
      </p>
    </>
  );
}

function timeLeft(iso: string): string {
  const ms = new Date(iso).getTime() - Date.now();
  if (ms <= 0) return "Ended";
  const h = Math.floor(ms / 3_600_000);
  if (h < 1) return "Ends in under an hour";
  if (h < 48) return `Ends in ${h} hour${h === 1 ? "" : "s"}`;
  return `Ends in ${Math.floor(h / 24)} days`;
}

/** Campaign header: the cause, who organises it, where the money lands, progress and the end date. */
function CampaignHero({ c }: { c: Campaign }) {
  const raised = c.raised != null ? Number(c.raised) : null;
  const target = c.target != null ? Number(c.target) : null;
  return (
    <>
      <section className="payhero" aria-label="Contribution campaign">
        <div className="chips" style={{ marginTop: 0 }}><span className="chip">{c.typeLabel}</span></div>
        <h1 style={{ margin: "10px 0 4px", fontSize: 24, lineHeight: 1.2 }}>{c.title}</h1>
        {c.beneficiaryNote && <p className="for" style={{ marginTop: 0 }}>{c.beneficiaryNote}</p>}
        {raised != null && (
          <p className="big" style={{ marginTop: 12 }}>{money(c.currency, raised)} <small>raised{target ? ` of ${money(c.currency, target)}` : ""}</small></p>
        )}
        {raised != null && target ? (
          <div className="progress" aria-hidden="true"><span style={{ width: `${Math.min(100, (raised / target) * 100)}%` }} /></div>
        ) : null}
        <div className="chips">
          <span className="chip">{c.contributors} contribution{c.contributors === 1 ? "" : "s"}</span>
          {c.endsAt && (
            <span className="chip" title={new Date(c.endsAt).toLocaleString()}>
              {timeLeft(c.endsAt)} · {new Date(c.endsAt).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
            </span>
          )}
        </div>
        {c.description && <p style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{c.description}</p>}
      </section>

      <section className="card" aria-label="Where your money goes">
        <h2>Where your money goes</h2>
        <div className="row"><span className="k">Organiser</span><span className="v">{c.organiser.name}{c.organiser.verified ? " ✓" : ""}</span></div>
        <div className="row"><span className="k">Lands in</span><span className="v">Their BukkaPay wallet ({c.currency})</span></div>
        <div className="row"><span className="k">Identity</span><span className="v">{c.organiser.verified ? "Verified by BukkaPay" : "Not yet verified"}</span></div>
        <div className="row"><span className="k">BukkaPay fee</span><span className="v">{Number(c.feePercent)}% of each contribution</span></div>
        <p className="hint">{c.destination}. Only give if you know the organiser or the cause. Contributions can't be reversed by BukkaPay once paid.</p>
      </section>

      {c.recent.length > 0 && (
        <section className="card" aria-label="Recent supporters">
          <h2>Recent supporters</h2>
          {c.recent.map((r, i) => (
            <div className="row" key={i}>
              <span className="k">{r.name}</span>
              <span className="v">{r.amount != null ? money(c.currency, Number(r.amount)) : new Date(r.at).toLocaleDateString()}</span>
            </div>
          ))}
        </section>
      )}
    </>
  );
}
