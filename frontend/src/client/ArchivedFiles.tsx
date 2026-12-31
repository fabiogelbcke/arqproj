import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, call, type Schemas } from "../api/client";
import { Button } from "../ui/Button";
import { DialogFrame } from "../ui/DialogFrame";
import { toast, toastError } from "../ui/Toast";
import { day } from "./format";

type Page = Schemas["PageOut"];
type Archived = Schemas["ArchivedOut"];

/** "Arquivos arquivados", below the stages in edit mode, for an office whose files
 *  are in Unio's own storage (A50): what was archived, or left with a hidden
 *  section, each with "Restaurar". Nothing is ever deleted (A31). */
export function ArchivedFiles({ page, slug, onChanged }: { page: Page; slug: string; onChanged: () => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="ghostline" type="button" onClick={() => setOpen(true)}>
        {t("archived.open")}
      </button>
      {open && <ArchivedDialog page={page} slug={slug} onChanged={onChanged} onClose={() => setOpen(false)} />}
    </>
  );
}

function ArchivedDialog({
  page,
  slug,
  onChanged,
  onClose,
}: {
  page: Page;
  slug: string;
  onChanged: () => void;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [files, setFiles] = useState<Archived[] | null>(null); // null: still asking
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    call(api.GET("/api/pages/{slug}/archived", { params: { path: { slug } } })).then(
      (found) => live && setFiles(found.files),
      (failure) => {
        if (!live) return;
        toastError(failure);
        onClose();
      },
    );
    return () => {
      live = false;
    };
    // Asked once, as it opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const restore = async (file: Archived) => {
    setBusy(true);
    try {
      await call(
        api.POST("/api/pages/{slug}/archived/{file_id}/restore", { params: { path: { slug, file_id: file.id } } }),
      );
      setFiles((all) => all && all.filter((other) => other.id !== file.id));
      toast(t("archived.restored", { name: file.name, stage: page.stages[file.position - 1]?.title ?? "" }));
      onChanged();
    } catch (failure) {
      toastError(failure);
    } finally {
      setBusy(false);
    }
  };
  return (
    <DialogFrame title={t("archived.title")} onClose={onClose} busy={busy}>
      <p className="archived__note">{t("archived.note")}</p>
      {files === null ? (
        <p role="status">{t("archived.loading")}</p>
      ) : files.length === 0 ? (
        <p role="status">{t("archived.none")}</p>
      ) : (
        <ul className="archived">
          {files.map((file) => (
            <li key={file.id}>
              <span className="archived__file">
                <strong>{file.name}</strong>
                <small>
                  {t("archived.where", {
                    stage: page.stages[file.position - 1]?.title ?? "",
                    day: day(file.archived_at, i18n.language, page.timezone),
                  })}
                </small>
              </span>
              <Button
                isDisabled={busy}
                aria-label={t("archived.restoreOf", { name: file.name })}
                onPress={() => void restore(file)}
              >
                {t("archived.restore")}
              </Button>
            </li>
          ))}
        </ul>
      )}
    </DialogFrame>
  );
}
