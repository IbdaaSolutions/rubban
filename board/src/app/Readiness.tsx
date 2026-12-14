import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type Readiness as Report, type ReadinessFolder } from "../api";
import { SettingsFrame } from "../components/SettingsFrame";
import { BackLink } from "../components/BackLink";
import { Ltr } from "../components/Ltr";
import { relativeAge } from "../components/time";
import { folderMark, foldersByProject } from "./dangerRules";
import { useLive } from "./live";
import { setupErrorText } from "./setupErrors";
import { ReadinessLine, RESULT_MARK } from "./Wizard";

// Settings → Readiness (012 US6, FR-025, FR-026; owner only, as the route): the wizard's check of
// this computer, again on demand, and each project's agent and lead folders: whether the folder is
// there and whether Claude Code has run in it before ("seen before", never "trusted"), each line
// with where the answer came from and when it was checked. What could not be checked says unknown.
export function Readiness() {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const [asked, setAsked] = useState(0);
  // Each check's own answer: "Check again" shows the new one, never the last one as if new (V).
  const [got, setGot] = useState<{ asked: number; report: Report | null; failed: string | null } | null>(null);
  useEffect(() => {
    let live = true;
    api.readiness().then(
      (report) => live && setGot({ asked, report, failed: null }),
      (err: unknown) => live && setGot({ asked, report: null, failed: setupErrorText(t, err) }),
    );
    return () => {
      live = false;
    };
  }, [asked, t]);
  const report = got?.asked === asked ? got.report : null;
  const failed = got?.asked === asked ? got.failed : null;
  const age = (iso: string | undefined) => {
    const at = iso ? Date.parse(iso) : NaN;
    return Number.isNaN(at) ? null : relativeAge(Math.max(0, (serviceNow().getTime() - at) / 1000), i18n.language);
  };
  const projects = report ? foldersByProject(report.folders ?? []) : [];
  return (
    <SettingsFrame
      titleId="readiness-title"
      title={t("readiness.title")}
      lede={t("readiness.note")}
      back={<BackLink />}
      className="readiness-page"
      head={
        <>
          {failed && (
            <p className="thread-result" role="alert">
              {failed}
            </p>
          )}
          {report === null && !failed && (
            <p className="thread-record-note" role="status">
              {t("wizard.readiness.checking")}
            </p>
          )}
          <div className="action-buttons">
            <button type="button" className="button" disabled={report === null && !failed} onClick={() => setAsked((n) => n + 1)}>
              {t("wizard.readiness.again")}
            </button>
          </div>
        </>
      }
    >
      {report?.groups.map((g) => (
        <section key={g.group} className="readiness-group frame-card" aria-labelledby={`readiness-${g.group}`}>
          <h2 id={`readiness-${g.group}`} className="wizard-subtitle">
            {t(`wizard.readiness.group.${g.group}`, { defaultValue: t("display.unknown") })}
          </h2>
          <ul className="readiness-list">
            {g.checks.map((c) => (
              <ReadinessLine key={c.id} check={c} age={age(c.checked_at ?? report.checked_at)} />
            ))}
          </ul>
        </section>
      ))}
      {report && (
        <section className="readiness-group frame-card" aria-labelledby="readiness-folders">
          <h2 id="readiness-folders" className="wizard-subtitle">
            {t("readiness.folders_title")}
          </h2>
          {projects.length === 0 && <p className="thread-record-note">{t("readiness.folders_empty")}</p>}
          {projects.map(([project, folders]) => (
            <section key={project} className="readiness-project" aria-label={t("readiness.folders_of", { project })}>
              <h3 className="readiness-project-name">
                <Ltr value={project} />
              </h3>
              <ul className="readiness-list">
                {folders.map((f) => (
                  <FolderLine key={`${f.project}/${f.agent}`} folder={f} age={age(f.checked_at ?? f.observed_at ?? report.checked_at)} />
                ))}
              </ul>
            </section>
          ))}
        </section>
      )}
    </SettingsFrame>
  );
}

function FolderLine({ folder, age }: { folder: ReadinessFolder; age: string | null }) {
  const { t } = useTranslation();
  const mark = folderMark(folder);
  const unknown = t("display.unknown");
  const lead = folder.kind === "lead" || folder.agent === "";
  const sourced = (source: string | undefined) => {
    const from = source ? t(`readiness.from.${source}`, { defaultValue: unknown }) : unknown;
    return age ? t("wizard.readiness.seen", { source: from, age }) : from;
  };
  return (
    <li className="readiness-line" data-result={mark}>
      <span className="readiness-mark" aria-hidden="true">
        {RESULT_MARK[mark] ?? "?"}
      </span>
      <span className="readiness-what">
        <strong>{lead ? t("room.lead") : <Ltr value={folder.agent} />}</strong>
        <span>{t(`readiness.state.${folder.state}`, { defaultValue: t("readiness.state.unknown") })}</span>
        <span className="thread-record-note">{sourced(folder.state_source)}</span>
        {folder.state === "present" && (
          <>
            <span>{t(`readiness.seen.${folder.seen_before}`, { defaultValue: t("readiness.seen.unknown") })}</span>
            <span className="thread-record-note">{sourced(folder.source)}</span>
          </>
        )}
      </span>
    </li>
  );
}
