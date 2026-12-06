"use client";

/**
 * Identity verification with Smile ID (opened from the BukkaPay app; the session in the URL is single-use and
 * expires in 20 minutes). The backend mints a Smile token bound to this customer and their ID number; Smile's
 * Web SDK then asks for consent, takes a selfie with liveness and photographs the document, and sends them
 * straight to Smile. Nothing captured here passes through this page's code. The verdict reaches BukkaPay by a
 * signed webhook, confirmed server-to-server, so nothing this page reports can approve anyone.
 */
import { useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ApiError, api } from "@/lib/api";
import { Check, Shield } from "@/lib/icons";

const SMILE_SCRIPT = "https://cdn.usesmileid.com/inline/v12/js/script.min.js";

type Config = {
  token: string; product: string; environment: "sandbox" | "production"; callbackUrl: string;
  partnerParams: Record<string, string>; script: string; returnUrl: string;
  partnerDetails: { partner_id: string; name: string; logo_url: string; policy_url: string; theme_color: string };
};
type SmileResult = { status: "success" | "failure" | "cancelled"; value?: { job_id?: string }; error_code?: string };
type Phase = "loading" | "ready" | "running" | "done" | "cancelled" | "error";

declare global {
  interface Window { SmileIdentity?: (config: Record<string, unknown>) => void }
}

const FAILURES: Record<string, string> = {
  CONSENT_DENIED: "Verification needs your consent. You can start again from the BukkaPay app.",
  DOCUMENTS_REJECTED: "The document photos couldn't be used. Start again with your original document in good light.",
  NOT_PERMITTED: "This verification isn't available. Start again from the BukkaPay app.",
};

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    if (window.SmileIdentity) return resolve();
    const el = document.createElement("script");
    el.src = src;
    el.async = true;
    el.onload = () => resolve();
    el.onerror = () => reject(new Error("The verification service didn't load. Check your connection and try again."));
    document.head.appendChild(el);
  });
}

export default function VerifyPage() {
  const { session } = useParams<{ session: string }>();
  const [phase, setPhase] = useState<Phase>("loading");
  const [message, setMessage] = useState("");
  const config = useRef<Config | null>(null);

  useEffect(() => {
    if (!/^[A-Za-z0-9_-]{20,64}$/.test(String(session))) {
      setPhase("error"); setMessage("This verification link isn't valid."); return;
    }
    (async () => {
      try {
        const cfg = await api<Config>("GET", `/api/public/kyc/smile/${session}`);
        if (cfg.script !== SMILE_SCRIPT) throw new Error("Unexpected verification service");
        config.current = cfg;
        await loadScript(SMILE_SCRIPT);
        setPhase("ready");
      } catch (e) {
        setPhase("error");
        setMessage(e instanceof ApiError && e.status === 404
          ? "This verification link has expired or was already used. Start again in the BukkaPay app."
          : (e as Error).message);
      }
    })();
  }, [session]);

  const start = () => {
    const cfg = config.current;
    if (!cfg || !window.SmileIdentity) return;
    setPhase("running");
    window.SmileIdentity({
      token: cfg.token,
      product: cfg.product,
      callback_url: cfg.callbackUrl,
      environment: cfg.environment,
      partner_details: cfg.partnerDetails,
      partner_params: cfg.partnerParams,
      onResult: async (result: SmileResult) => {
        if (result.status === "success") {
          try {
            await api("POST", `/api/public/kyc/smile/${session}/submitted`, { jobId: result.value?.job_id ?? null });
          } catch { /* the webhook still carries the verdict */ }
          setPhase("done");
          setTimeout(() => { window.location.href = cfg.returnUrl; }, 1500);
        } else if (result.status === "cancelled") {
          setPhase("cancelled");
        } else {
          setPhase("error");
          setMessage(FAILURES[result.error_code ?? ""] ?? "Verification didn't go through. Start again from the BukkaPay app.");
        }
      },
    });
  };

  const back = config.current?.returnUrl ?? "bukkapay://kyc-verification";
  return (
    <div className="card hero">
      <h1 style={{ fontSize: 22, margin: "0 0 8px", display: "flex", alignItems: "center", gap: 8 }}>
        <Shield /> Verify your identity
      </h1>
      {phase === "loading" && <div className="spinner" role="status" aria-label="Loading" />}
      {phase === "ready" && (
        <>
          <p className="muted">
            You&apos;ll take a short selfie video and photograph your identity document. Have your original document
            with you and find good light.
          </p>
          <p className="hint">
            Verification is done by our partner Smile ID. Your photos go straight to them, are kept as South African
            law (FICA) requires and are handled under POPIA. See our <a href={config.current?.partnerDetails.policy_url}
            target="_blank" rel="noopener noreferrer">privacy policy</a>.
          </p>
          <button className="btn" onClick={start} style={{ marginTop: 14 }}>Start verification</button>
        </>
      )}
      {phase === "running" && <p className="muted">Follow the steps on screen…</p>}
      {phase === "done" && (
        <div className="receipt">
          <Check />
          <p style={{ fontWeight: 800, fontSize: 18 }}>Submitted</p>
          <p className="muted">We&apos;ll let you know in the app as soon as it&apos;s checked.</p>
          <a className="btn" href={back}>Back to BukkaPay</a>
        </div>
      )}
      {phase === "cancelled" && (
        <>
          <p className="muted">Verification was cancelled.</p>
          <button className="btn" onClick={start}>Try again</button>
          <p className="hint center"><a href={back}>Back to BukkaPay</a></p>
        </>
      )}
      {phase === "error" && (
        <>
          <p className="muted">{message}</p>
          <p className="hint center"><a href={back}>Back to BukkaPay</a></p>
        </>
      )}
    </div>
  );
}
