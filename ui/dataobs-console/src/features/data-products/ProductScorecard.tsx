import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { StateChip } from "./StateChip";
import {
  buildScorecard,
  type ImpactResponse,
  type ScorecardPanel,
} from "./scorecardModel";
import "./dataProducts.css";

export function ProductScorecard({
  tenant,
  environment,
  productId,
  only,
}: {
  tenant: string;
  environment: string;
  productId: string;
  only?: ScorecardPanel["key"];
}) {
  const [impact, setImpact] = useState<ImpactResponse>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api
      .dataProductSection(
        tenant,
        environment,
        productId,
        "impact",
        controller.signal,
      )
      .then((v) => setImpact(v as ImpactResponse))
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [tenant, environment, productId]);
  if (!impact && !failed)
    return <p role="status">Loading trust and SLO evidence…</p>;
  const panels = buildScorecard(impact, failed).filter(
    (p) => !only || p.key === only,
  );
  return (
    <section className="dp-scorecard" aria-label="Trust and SLO scorecard">
      {panels.map((p) => (
        <article
          key={p.key}
          className={`dp-panel dp-panel--${p.state}`}
          aria-labelledby={`dp-${p.key}`}
          role={p.state === "error" ? "alert" : undefined}
        >
          <h3 id={`dp-${p.key}`}>{p.title}</h3>
          <StateChip state={p.state} />
          <p className="dp-headline">{p.headline}</p>
          <p>{p.detail}</p>
          {p.facts.length > 0 && (
            <dl>
              {p.facts.map((f) => (
                <div key={f.label}>
                  <dt>{f.label}</dt>
                  <dd>
                    {f.value} {f.state && <StateChip state={f.state} />}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </article>
      ))}
    </section>
  );
}
