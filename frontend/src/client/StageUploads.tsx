// Edit mode: the prototype's drop area under each stage's files (and each of its
// sections'), "Nova seção", and each file's menu ("Enviar nova versão", "Mover
// para…", "Ocultar do cliente"). A section is a subfolder of the stage's folder,
// named by its name. Files go from the browser
// straight to Drive (A31): the app opens the upload, the browser sends the bytes to
// the address it gets. Versions come from the names (A25): a new version is saved
// as the next "vN", which the app names.
import { useEffect, useId, useRef, useState } from "react";
import { Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";
import { useTranslation } from "react-i18next";

import { ApiError, api, call, type Schemas } from "../api/client";
import { LIMITS } from "../api/limits";
import { capture } from "../posthog";
import { Button } from "../ui/Button";
import { errorMessage } from "../ui/ErrorNotice";
import { ConfirmDialog } from "../ui/ConfirmDialog";
import { ImageCropDialog } from "../ui/ImageCropDialog";
import { MoreIcon } from "../ui/MoreIcon";
import { NameDialog } from "../ui/NameDialog";
import { PendingContent } from "../ui/PendingContent";
import { ProgressBar } from "../ui/ProgressBar";
import { TextInput } from "../ui/TextInput";
import { toast, toastError } from "../ui/Toast";
import styles from "../ui/ui.module.css";
import { useDismiss } from "../ui/useDismiss";
import { fileSource, ownStorage, type Page } from "./format";
import { fromComputer } from "./fileDrag";

type Staff = NonNullable<Page["staff"]>;
type FileItem = Schemas["FileOut"];
type Match = Schemas["MatchOut"];

export const UPLOAD_MAX_MB = 100; // on Drive

/** The largest file this office may send, in MB: more on Unio's own storage (A50). */
export const maxMb = (staff: Staff) => staff.upload_max_mb ?? UPLOAD_MAX_MB;
// The server's own limits: 500 million bytes there, 100 MiB on Drive.
const maxBytes = (staff: Staff) =>
  staff.upload_max_mb ? staff.upload_max_mb * 1_000_000 : UPLOAD_MAX_MB * 1024 * 1024;

// Waits before trying again after a break: about half a minute in all.
const RETRY_WAITS = [1000, 2000, 4000, 8000, 16000];
// Files going up at once from one drop; the rest wait their turn, so a drop of
// dozens neither shares the connection between them all nor opens every upload.
export const SENDING_AT_ONCE = 3;

/** `work` on each item, at most `limit` at a time, results in the items' order. */
export async function inTurns<T, R>(items: T[], limit: number, work: (item: T) => Promise<R>): Promise<R[]> {
  const results: R[] = [];
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const i = next++;
      results[i] = await work(items[i]!);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return results;
}

/** One PUT, reporting how much of its body went (which fetch can't). Resolves
 *  with any answer; rejects only when the connection breaks. */
function put(
  url: string,
  body: Blob | null,
  headers: Record<string, string>,
  onSent?: (loaded: number) => void,
): Promise<XMLHttpRequest> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", url);
    for (const [name, value] of Object.entries(headers)) request.setRequestHeader(name, value);
    if (onSent) request.upload.onprogress = (event) => onSent(event.loaded);
    request.onload = () => resolve(request);
    request.onerror = () => reject(new ApiError("network"));
    request.send(body);
  });
}

class Refused extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
  ) {
    super(String(status));
  }
}

/** Sending failed for good. The app never sees these bytes, so the page reports
 *  it (`/uploads/failed`) to have it logged and get the support code. */
export class UploadBroke extends Error {
  constructor(
    readonly status: number, // Google's last answer; 0 when the connection kept breaking
    readonly detail: string,
  ) {
    super("upload_broke");
  }
}

/** Worth another try later: Google busy (5xx) or asking us to slow down (429). */
const passing = (status: number) => status >= 500 || status === 429;

const refused = (answer: XMLHttpRequest) => new Refused(answer.status, (answer.responseText ?? "").slice(0, 500));

/** How much of the file the upload session already has (Google's resumable
 *  protocol): all of it once it answered 200/201, else its "Range". */
async function received(url: string, size: number): Promise<number> {
  const answer = await put(url, null, { "Content-Range": `bytes */${size}` });
  if (answer.status < 300) return size;
  if (passing(answer.status)) throw new Error("busy"); // a break: ask again later
  if (answer.status !== 308) throw refused(answer); // the session is gone
  const range = /bytes=0-(\d+)/.exec(answer.getResponseHeader("Range") ?? "");
  return range ? Number(range[1]) + 1 : 0;
}

/** Sends the file to its upload session. After a break (a lost connection, a
 *  5xx, a 429) it asks the session how much arrived and sends the rest, so a large
 *  file need not start over (plan section 11). A refusal (4xx) is final. */
export async function sendFile(
  url: string,
  file: File,
  onProgress: (fraction: number) => void,
  waits: number[] = RETRY_WAITS,
): Promise<void> {
  let last = { status: 0, detail: "the connection kept breaking" };
  for (let attempt = 0; ; attempt += 1) {
    try {
      const from = attempt === 0 ? 0 : await received(url, file.size);
      if (attempt > 0 && from >= file.size) {
        onProgress(1); // it had all arrived before the connection broke
        return;
      }
      const headers: Record<string, string> =
        from === 0
          ? file.type
            ? { "Content-Type": file.type }
            : {}
          : { "Content-Range": `bytes ${from}-${file.size - 1}/${file.size}` };
      const answer = await put(url, from ? file.slice(from) : file, headers, (loaded) =>
        onProgress(file.size ? (from + loaded) / file.size : 1),
      );
      if (answer.status < 300) {
        onProgress(1); // all of it, even when the browser told no progress on the way
        return;
      }
      if (!passing(answer.status)) throw refused(answer);
      last = { status: answer.status, detail: (answer.responseText ?? "").slice(0, 500) };
    } catch (failure) {
      if (failure instanceof Refused) throw new UploadBroke(failure.status, failure.detail);
      // A break: try again below.
    }
    if (attempt >= waits.length) throw new UploadBroke(last.status, last.detail);
    await new Promise((resume) => setTimeout(resume, waits[attempt]));
  }
}

const message = (failure: unknown, max: number) => errorMessage(failure, { max });

// New versions whose upload broke, by the file on this computer: sent again, the
// server goes on with the version it had numbered (A50). Gone with the page.
const broken = new Map<string, string>();
const sameFile = (staff: Staff, file: File) =>
  [staff.project_id, file.name, file.size, file.lastModified].join("/");

/** Opens the upload and sends the file. `versionOf`: a file's key, to save this
 *  one as the next version of its document, in its folder; else `section`, the
 *  stage's section it goes into (none: the stage's own folder). */
export async function uploadFile(
  staff: Staff,
  position: number,
  file: File,
  onProgress: (fraction: number) => void,
  versionOf?: string,
  section?: string,
): Promise<void> {
  if (file.size > maxBytes(staff)) throw new ApiError("file_too_large");
  const path = { project_id: staff.project_id, position };
  const id = sameFile(staff, file);
  const again = versionOf && broken.get(id);
  broken.delete(id); // another at once is an upload of its own
  const opened = await call(
    api.POST("/api/projects/{project_id}/stages/{position}/uploads", {
      params: { path },
      body: {
        row_version: staff.row_version,
        name: file.name,
        size: file.size,
        mime_type: file.type,
        ...(again ? { again } : {}),
        ...(versionOf ? { version_of: versionOf } : section ? { folder: section } : {}),
      },
    }),
  );
  await sendFile(opened.upload_url, file, onProgress).catch((broke) => {
    if (versionOf && opened.upload) broken.set(id, opened.upload);
    return broke instanceof UploadBroke
      ? call(
          api.POST("/api/projects/{project_id}/stages/{position}/uploads/failed", {
            params: { path },
            body: { name: file.name, size: file.size, status: broke.status, detail: broke.detail },
          }),
        ) // always an error: "upload_failed", with the support code
      : Promise.reject(broke);
  });
  if (opened.upload) await reportDone(path, opened.upload);
}

/** Says the file is all there, so the page shows it (A50). The bytes are safe by
 *  now: a break here is tried again, and the server finds it by itself later. */
async function reportDone(path: { project_id: string; position: number }, upload: string, waits: number[] = RETRY_WAITS) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      await call(
        api.POST("/api/projects/{project_id}/stages/{position}/uploads/done", { params: { path }, body: { upload } }),
      );
      return;
    } catch (failure) {
      const again = failure instanceof ApiError && ["network", "files_unavailable"].includes(failure.code);
      if (!again || attempt >= waits.length) throw failure;
      await new Promise((resume) => setTimeout(resume, waits[attempt]));
    }
  }
}

type Answer = "version" | "separate" | "cancel";

/** The prototype's "É uma nova versão?": the current file stays and becomes an
 *  older version, the new one is saved as the next. Closing it skips the file. */
function VersionQuestion({ match, onAnswer }: { match: Match; onAnswer: (answer: Answer) => void }) {
  const { t } = useTranslation();
  return (
    <ModalOverlay className={styles.confirmOverlay} isDismissable isOpen onOpenChange={(open) => !open && onAnswer("cancel")}>
      <Modal className={styles.confirmModal}>
        <Dialog role="alertdialog" className={styles.confirmDialog}>
          <Heading slot="title" className={styles.confirmTitle}>
            {t("edit.versionTitle")}
          </Heading>
          <p className={styles.confirmText}>{t("edit.versionExists", { name: match.document })}</p>
          <div className="vflow">
            <div>
              <span>{t("edit.versionCurrent")}</span>
              <div>
                <p>{match.current}</p>
                <p>{t("edit.versionCurrentNote", { version: match.current_version })}</p>
              </div>
            </div>
            <div className="new">
              <span>{t("edit.versionNew")}</span>
              <div>
                <p>
                  <b>{match.saved_as}</b>
                </p>
                <p>{t("edit.versionNewNote")}</p>
              </div>
            </div>
          </div>
          <div className={styles.confirmActions}>
            <Button onPress={() => onAnswer("separate")}>{t("edit.versionNo")}</Button>
            <Button variant="primary" onPress={() => onAnswer("version")} autoFocus>
              {t("edit.versionYes", { version: match.next_version })}
            </Button>
          </div>
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}

type Sending = { id: number; name: string; progress: number; failed?: string };

// A drop already taken by a section, which its stage around it leaves alone.
const taken = new WeakSet<Event>();

/** "Solte arquivos aqui ou escolha no computador", and how each upload goes.
 *  With `section`, a smaller one under that section's files, sending into it.
 *  `bare` draws no area: the stage or section around it takes the files dropped
 *  anywhere on it, and its "+" card opens the chooser (Comparisons). */
export function StageDrop({
  staff,
  position,
  folder,
  section,
  inputId: chooserId,
  bare = false,
  onChanged,
}: {
  staff: Staff;
  position: number;
  folder: string; // the folder's path, as staff know it in Drive
  section?: string;
  inputId?: string; // its file chooser's, for the "+" card to open (Comparisons)
  bare?: boolean;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const unique = useId();
  // The stage's own keeps its id.
  const inputId = chooserId ?? (section ? `up-${position}${unique}` : `up-${position}`);
  const [over, setOver] = useState(false);
  const chooser = useRef<HTMLInputElement>(null);
  const touch = window.matchMedia?.("(pointer: coarse)").matches ?? false;
  const [sending, setSending] = useState<Sending[]>([]);
  const next = useRef(0);
  const update = (id: number, change: Partial<Sending>) =>
    setSending((all) => all.map((item) => (item.id === id ? { ...item, ...change } : item)));
  const [asking, setAsking] = useState<{ match: Match; answer: (answer: Answer) => void } | null>(null);

  /** Listed at once, waiting its turn at 0%. */
  const listed = (file: File) => {
    const id = (next.current += 1);
    setSending((all) => [...all, { id, name: file.name, progress: 0 }]);
    return id;
  };
  const sendOne = async (id: number, file: File, versionOf?: string) => {
    try {
      await uploadFile(staff, position, file, (progress) => update(id, { progress }), versionOf, section);
      setSending((all) => all.filter((item) => item.id !== id));
      return true;
    } catch (failure) {
      update(id, { failed: message(failure, maxMb(staff)) });
      return false;
    }
  };

  /** Each file named like a document already in the stage: a new version of it?
   *  One question at a time; the files then go up together. One too large asks
   *  nothing: it fails on its own when sent. */
  const choose = async (files: File[]) => {
    const names = files.filter((file) => file.size <= maxBytes(staff)).map((file) => file.name);
    // The server takes so many names a check: a large drop asks in batches.
    const matches: Match[] = [];
    for (let from = 0; from < names.length; from += LIMITS.uploadCheckNames) {
      const found = await call(
        api.POST("/api/projects/{project_id}/stages/{position}/uploads/check", {
          params: { path: { project_id: staff.project_id, position } },
          body: {
            row_version: staff.row_version,
            names: names.slice(from, from + LIMITS.uploadCheckNames),
            ...(section ? { folder: section } : {}),
          },
        }),
      );
      matches.push(...found.matches);
    }
    const chosen: { file: File; versionOf?: string }[] = [];
    for (const file of files) {
      const match = file.size <= maxBytes(staff) && matches.find((candidate) => candidate.name === file.name);
      if (!match) {
        chosen.push({ file });
        continue;
      }
      const answer = await new Promise<Answer>((resolve) => setAsking({ match, answer: resolve }));
      setAsking(null);
      if (answer === "version") chosen.push({ file, versionOf: match.key });
      else if (answer === "separate") chosen.push({ file }); // saved apart: "Planta (2).pdf"
    }
    return chosen;
  };

  const upload = async (files: File[]) => {
    if (!files.length) return;
    let chosen;
    try {
      chosen = await choose(files);
    } catch (failure) {
      toastError(failure, { max: maxMb(staff) });
      return;
    }
    const queued = chosen.map(({ file, versionOf }) => ({ id: listed(file), file, versionOf }));
    const sent = (
      await inTurns(queued, SENDING_AT_ONCE, ({ id, file, versionOf }) => sendOne(id, file, versionOf))
    ).filter(Boolean).length;
    if (sent) {
      capture("files_uploaded", { file_count: sent, stage_position: position });
      toast(t("edit.uploaded", { count: sent }));
      onChanged(); // the page lists Drive again (A10)
    }
  };

  // Bare: the stage's or section's own box takes files from the computer (a card
  // dragged from the page is a move: fileDrag), outlined while they're over it.
  const latest = useRef(upload);
  latest.current = upload;
  useEffect(() => {
    const box = bare ? chooser.current?.closest<HTMLElement>(section ? ".file-section" : ".stage") : null;
    if (!box) return;
    const outside = (event: DragEvent) => !fromComputer(event.dataTransfer);
    const mark = (on: boolean) => box.classList.toggle("is-drop-target", on);
    const onOver = (event: DragEvent) => {
      if (outside(event)) return;
      // Over one of its sections: that section takes it, not the stage.
      if (taken.has(event)) return mark(false);
      taken.add(event);
      event.preventDefault();
      mark(true);
    };
    const onLeave = (event: DragEvent) => {
      if (!box.contains(event.relatedTarget as Node | null)) mark(false);
    };
    const onDrop = (event: DragEvent) => {
      if (outside(event) || taken.has(event)) return;
      taken.add(event);
      event.preventDefault();
      mark(false);
      void latest.current([...(event.dataTransfer?.files ?? [])]);
    };
    box.addEventListener("dragover", onOver);
    box.addEventListener("dragleave", onLeave);
    box.addEventListener("drop", onDrop);
    return () => {
      box.removeEventListener("dragover", onOver);
      box.removeEventListener("dragleave", onLeave);
      box.removeEventListener("drop", onDrop);
      mark(false);
    };
  }, [bare, section]);

  const chooserInput = (
    <input
      ref={chooser}
      type="file"
      id={inputId}
      aria-label={section ? t("edit.sendToSection", { section }) : bare ? t("edit.sendToStage") : undefined}
      hidden={bare}
      multiple
      onChange={(event) => {
        void upload([...(event.target.files ?? [])]);
        event.target.value = ""; // the same file can be chosen again
      }}
    />
  );

  return (
    <>
      {bare ? (
        chooserInput
      ) : (
        <div
          className={`drop${section ? " drop--section" : ""}${over ? " over" : ""}`}
          data-tour={section ? undefined : "upload"}
          // A click anywhere in the area chooses files, not only on its link (whose
          // label opens the chooser itself).
          onClick={(event) => {
            if (!(event.target as Element).closest("label, input")) chooser.current?.click();
          }}
          onDragOver={(event) => {
            if (!fromComputer(event.dataTransfer)) return; // a card: the stage moves it
            event.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(event) => {
            setOver(false);
            if (!fromComputer(event.dataTransfer)) return;
            event.preventDefault();
            void upload([...event.dataTransfer.files]);
          }}
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
            <path d="M12 16V4M7 9l5-5 5 5" />
            <path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4" />
          </svg>
          {/* A touch screen has nothing to drag: the whole area opens the picker. */}
          {!touch && <span>{t("edit.dropFiles")}</span>}
          {chooserInput}
          <label htmlFor={inputId}>{touch ? t("edit.tapToChoose") : t("edit.chooseFiles")}</label>
          <small>
            {section
              ? t("edit.dropNoteSection", { section, max: maxMb(staff) })
              : t(ownStorage(staff) ? "edit.dropNoteOwn" : "edit.dropNote", { folder, max: maxMb(staff) })}
          </small>
        </div>
      )}
      {sending.length > 0 && (
        <ul className="uploads" aria-live="polite">
          {sending.map((item) => (
            <li key={item.id} className={item.failed ? "uploads__failed" : undefined}>
              <span className="uploads__name">{item.name}</span>
              {item.failed ? (
                <>
                  <span role="alert">{item.failed}</span>
                  <button
                    className="b b--ghost b--small"
                    type="button"
                    onClick={() => setSending((all) => all.filter((other) => other.id !== item.id))}
                  >
                    {t("edit.dismiss")}
                  </button>
                </>
              ) : (
                <>
                  <span className="uploads__percent" aria-hidden="true">
                    {Math.round(item.progress * 100)}%
                  </span>
                  <ProgressBar
                    className="uploads__bar"
                    value={item.progress}
                    label={t("edit.sending", { name: item.name })}
                  />
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {asking && <VersionQuestion match={asking.match} onAnswer={asking.answer} />}
    </>
  );
}

/** Moves a file to a stage (from 1), into one of its sections or not: from
 *  "Mover para…" and from dragging its card (fileDrag). */
export const moveRequest = (page: Page, slug: string, key: string, to: { position: number; section: string | null }) =>
  call(
    api.POST("/api/pages/{slug}/files/{key}/move", {
      params: { path: { slug, key } },
      body: { position: to.position, row_version: page.staff!.row_version, ...(to.section ? { folder: to.section } : {}) },
    }),
  );

export type MovePlace = { position: number; section: string | null; label: string; done: string };

/** Where "Mover para…" offers to put a file: every stage, and under each its
 *  sections, but not where the file is now. */
export function movePlaces(page: Page, sections: string[][], position: number, folder: string | null): MovePlace[] {
  return page.stages.flatMap((stage, i) => {
    const title = `${String(i + 1).padStart(2, "0")} ${stage.title}`;
    return [
      { position: i + 1, section: null as string | null, label: title, done: stage.title },
      ...(sections[i] ?? []).map((section) => ({
        position: i + 1,
        section,
        label: `${title} › ${section}`,
        done: `${stage.title} › ${section}`,
      })),
    ].filter((place) => place.position !== position || place.section !== folder);
  });
}

/** The "⋯" on each file in edit mode: set as cover (images), move to another
 *  stage or section, hide from the client. Changes are made here, not in Drive (A34). */
export function FileMenu({
  slug,
  file,
  page,
  position,
  folder = null,
  sections = [],
  onChanged,
}: {
  slug: string;
  file: FileItem;
  page: Page;
  position: number; // the stage it is in, from 1
  folder?: string | null; // its section, if it's in one
  sections?: string[][]; // each stage's sections, by the stage's index
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<false | "menu" | "move">(false);
  const menu = useRef<HTMLDivElement>(null);
  useDismiss(menu, open !== false, () => setOpen(false));
  const [busy, setBusy] = useState(false);
  const path = { slug, key: file.key };
  // "Enviar nova versão": the chosen file goes up as the next version (A25).
  const versionChooser = useRef<HTMLInputElement>(null);
  const [sendingVersion, setSendingVersion] = useState<number | null>(null); // its progress
  const sendVersion = async (chosen: File) => {
    setBusy(true);
    setSendingVersion(0);
    try {
      await uploadFile(page.staff!, position, chosen, setSendingVersion, file.key);
      toast(t("edit.newVersionSent", { name: file.name }));
      onChanged(); // the page lists Drive again (A10)
    } catch (failure) {
      toastError(failure, { max: maxMb(page.staff!) });
    } finally {
      setBusy(false);
      setSendingVersion(null);
    }
  };
  const act = async (request: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await request();
      setOpen(false);
      toast(done);
      onChanged();
    } catch (failure) {
      toastError(failure, { max: maxMb(page.staff!) });
    } finally {
      setBusy(false);
    }
  };
  const own = ownStorage(page.staff!);
  const hide = () =>
    act(
      () => call(api.POST("/api/pages/{slug}/files/{key}/hide", { params: { path } })),
      // Every version goes (the server hides the whole document).
      t(own ? "edit.fileHiddenOwn" : file.older.length ? "edit.fileHiddenVersions" : "edit.fileHidden", {
        name: file.name,
      }),
    );
  const show = () =>
    act(
      () => call(api.POST("/api/pages/{slug}/files/{key}/show", { params: { path } })),
      t("edit.fileShown", { name: file.name }),
    );
  const archive = () =>
    act(
      () => call(api.POST("/api/pages/{slug}/files/{key}/archive", { params: { path } })),
      t("edit.fileArchived", { name: file.name }),
    );
  // "Definir como capa": the image, cropped to the cover's shape here, goes up as the
  // cover (a copy: the file stays where it is).
  const [cropping, setCropping] = useState(false);
  const cover = (cropped: File) =>
    act(
      () =>
        call(
          api.PUT("/api/projects/{project_id}/cover", {
            params: { path: { project_id: page.staff!.project_id } },
            // OpenAPI describes an uploaded file as a binary string; it is the File.
            body: { file: cropped as unknown as string },
            bodySerializer: (body) => {
              const form = new FormData();
              form.append("file", body.file as unknown as Blob, cropped.name);
              return form;
            },
          }),
        ),
      t("edit.coverSet", { name: file.name }),
    );
  // "Renomear": the name only; its extension stays (as the server keeps it), and
  // every version is renamed with it.
  // Its own state, as the cover's cropping: the dialog takes the focus out of the
  // menu, which closes on blur.
  const [renaming, setRenaming] = useState(false);
  const [base, extension] = splitExtension(file.name);
  const rename = async (name: string) => {
    setBusy(true);
    try {
      await call(api.POST("/api/pages/{slug}/files/{key}/rename", { params: { path }, body: { name } }));
      setRenaming(false); // refused, it stays open with the name to change
      toast(t("edit.fileRenamed", { name: name + extension }));
      onChanged();
    } catch (failure) {
      toastError(failure);
    } finally {
      setBusy(false);
    }
  };
  const places = movePlaces(page, sections, position, folder);
  const move = (to: MovePlace) =>
    act(() => moveRequest(page, slug, file.key, to), t("edit.fileMoved", { name: file.name, stage: to.done }));
  return (
    <div
      ref={menu}
      className={`filemenu menu${open ? " is-open" : ""}`}
      onBlur={(event) => !event.currentTarget.contains(event.relatedTarget) && setOpen(false)}
    >
      <button
        type="button"
        aria-haspopup="true"
        aria-expanded={open !== false}
        aria-label={t("edit.fileActions", { name: file.name })}
        onClick={() => setOpen(open ? false : "menu")}
      >
        <MoreIcon />
      </button>
      <input
        ref={versionChooser}
        type="file"
        hidden
        // The same type as the document, or it wouldn't be a version of it.
        accept={file.name.includes(".") ? `.${file.name.split(".").pop()}` : undefined}
        aria-label={t("edit.newVersion")}
        onChange={(event) => {
          const chosen = event.target.files?.[0];
          event.target.value = ""; // the same file can be chosen again
          if (chosen) void sendVersion(chosen);
        }}
      />
      {sendingVersion !== null && (
        <ProgressBar
          className="filemenu__progress"
          value={sendingVersion}
          label={t("edit.sending", { name: file.name })}
        />
      )}
      {open === "menu" && (
        <div className="menu__list" role="menu">
          <button
            type="button"
            role="menuitem"
            disabled={busy}
            onClick={() => {
              setOpen(false);
              versionChooser.current?.click();
            }}
          >
            {t("edit.newVersion")}
            <small>{t("edit.newVersionNote")}</small>
          </button>
          <button
            type="button"
            role="menuitem"
            disabled={busy}
            onClick={() => {
              setOpen(false);
              setRenaming(true);
            }}
          >
            {t("edit.renameFile")}
          </button>
          {file.kind === "image" && (
            <button
              type="button"
              role="menuitem"
              disabled={busy}
              onClick={() => {
                setOpen(false);
                setCropping(true);
              }}
            >
              {t("edit.setCover")}
            </button>
          )}
          {places.length > 0 && (
            <button type="button" role="menuitem" disabled={busy} onClick={() => setOpen("move")}>
              {t("edit.moveFile")}
            </button>
          )}
          <hr />
          {file.hidden ? (
            <button type="button" role="menuitem" disabled={busy} onClick={() => void show()}>
              {t("edit.showFile")}
            </button>
          ) : (
            <button type="button" role="menuitem" disabled={busy} onClick={() => void hide()}>
              {t("edit.hideFile")}
              <small>{t(own ? "edit.hideFileNoteOwn" : "edit.hideFileNote")}</small>
            </button>
          )}
          {own && (
            <button type="button" role="menuitem" disabled={busy} onClick={() => void archive()}>
              {t("edit.archiveFile")}
              <small>{t("edit.archiveFileNote")}</small>
            </button>
          )}
        </div>
      )}
      {open === "move" && (
        <div className="menu__list" role="menu" aria-label={t("edit.moveFileTo", { name: file.name })}>
          {places.map((place) => (
            <button
              key={`${place.position}/${place.section ?? ""}`}
              type="button"
              role="menuitem"
              className={place.section ? "menu__sub" : undefined}
              disabled={busy}
              onClick={() => void move(place)}
            >
              {place.label}
            </button>
          ))}
          <hr />
          <button type="button" role="menuitem" disabled={busy} onClick={() => setOpen("menu")}>
            {t("edit.menuBack")}
          </button>
        </div>
      )}
      {renaming && (
        <NameDialog
          title={t("edit.renameFile")}
          label={t("edit.fileName")}
          initial={base}
          description={[
            extension && t("edit.fileNameKeeps", { extension }),
            file.older.length > 0 && t("edit.fileNameVersions", { count: file.older.length + 1 }),
          ]
            .filter(Boolean)
            .join(" ")}
          confirm={t("projectSettings.save")}
          maxLength={LIMITS.fileName}
          busy={busy}
          onConfirm={(name) => void rename(name)}
          onCancel={() => setRenaming(false)}
        />
      )}
      {cropping && (
        <ImageCropDialog
          source={fileSource.address(slug, file.key, "inline")!}
          kind="cover"
          name="capa.jpg"
          onCancel={() => setCropping(false)}
          onCropped={(cropped) => {
            setCropping(false);
            void cover(cropped);
          }}
        />
      )}
    </div>
  );
}

/** "Nova seção", under a stage's drop area: a titled group of the stage's files
 *  (a subfolder of its folder in Drive). It shows at once in edit mode, with its
 *  own drop area; clients see it once it holds a file. */
export function AddSection({
  staff,
  position,
  sections,
  onChanged,
}: {
  staff: Staff;
  position: number;
  sections: string[]; // the stage's, to refuse a name it has before asking
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const id = useId();
  // Not while saving: the page may list the new section before the answer comes.
  const taken = !busy && sections.some((section) => section.toLocaleLowerCase() === name.trim().toLocaleLowerCase());
  const close = () => {
    setNaming(false);
    setName("");
  };
  const create = async () => {
    setBusy(true);
    try {
      await call(
        api.POST("/api/projects/{project_id}/stages/{position}/folders", {
          params: { path: { project_id: staff.project_id, position } },
          body: { row_version: staff.row_version, name: name.trim() },
        }),
      );
      toast(t("edit.sectionAdded", { name: name.trim() }));
      close();
      onChanged(); // the page lists Drive again, with the new section
    } catch (failure) {
      toastError(failure);
    } finally {
      setBusy(false);
    }
  };
  if (!naming)
    return (
      <button className="ghostline addsection" type="button" onClick={() => setNaming(true)}>
        + {t("edit.addSection")}
      </button>
    );
  const submit = () => name.trim() && !taken && !busy && void create();
  // Not a <form>: in "Editar etapa" the whole stage is inside the stage's form,
  // which Enter (or Escape) here would save (or close) too.
  return (
    <div
      className="addsection-form"
      role="group"
      aria-label={t("edit.addSection")}
      onKeyDown={(event) => {
        // Enter in the name creates it (and would otherwise submit the stage's
        // form); on a button it presses that button, as anywhere.
        const naming = event.key === "Enter" && event.target instanceof HTMLInputElement;
        if (event.key !== "Escape" && !naming) return;
        event.preventDefault();
        event.stopPropagation();
        if (naming) submit();
        else close();
      }}
    >
      <label htmlFor={id}>{t("edit.sectionName")}</label>
      <TextInput
        className="input"
        id={id}
        value={name}
        maxLength={LIMITS.sectionName}
        autoFocus
        placeholder={t("edit.sectionPlaceholder")}
        aria-invalid={taken || undefined}
        aria-describedby={taken ? `${id}-taken` : undefined}
        onChange={(event) => setName(event.target.value)}
      />
      {taken && (
        <p className="addsection-form__error" id={`${id}-taken`}>
          {t("errors.folder_exists")}
        </p>
      )}
      <div className="addsection-form__actions">
        <button className="b b--small" type="button" onClick={close}>
          {t("projectSettings.cancel")}
        </button>
        <button
          className="b b--small b--primary"
          type="button"
          disabled={busy || !name.trim() || taken}
          aria-busy={busy || undefined}
          onClick={submit}
        >
          <PendingContent pending={busy}>{t("edit.add")}</PendingContent>
        </button>
      </div>
    </div>
  );
}

/** "Planta.pdf" as ["Planta", ".pdf"]: the extension as the server reads it (one to
 *  five letters or digits after the last dot), or none. */
export function splitExtension(name: string): [string, string] {
  const dot = name.lastIndexOf(".");
  if (dot > 0 && /^[a-z0-9]{1,5}$/i.test(name.slice(dot + 1))) return [name.slice(0, dot), name.slice(dot)];
  return [name, ""];
}

/** The "⋯" on a section's title in edit mode: "Renomear seção" and "Ocultar
 *  seção" (its folder renamed "_name": off the page, still in Drive with its
 *  files). Only for sections the app made (drive.file); for one made straight in
 *  Drive the site says to change it there. */
export function SectionMenu({
  staff,
  position,
  section,
  count,
  sections,
  onChanged,
}: {
  staff: Staff;
  position: number;
  section: string;
  count: number; // its files, for the question before hiding it
  sections: string[]; // the stage's, to refuse a name another one has
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<false | "menu" | "rename" | "hide">(false);
  const menu = useRef<HTMLSpanElement>(null);
  useDismiss(menu, open === "menu", () => setOpen(false));
  const [busy, setBusy] = useState(false);
  const path = { project_id: staff.project_id, position };
  const change = async (request: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await request();
      setOpen(false);
      toast(done);
      onChanged(); // the page lists Drive again
    } catch (failure) {
      toastError(failure);
    } finally {
      setBusy(false);
    }
  };
  const rename = (name: string) =>
    change(
      () =>
        call(
          api.POST("/api/projects/{project_id}/stages/{position}/folders/rename", {
            params: { path },
            body: { row_version: staff.row_version, name: section, new_name: name },
          }),
        ),
      t("edit.sectionRenamed", { name }),
    );
  const hide = () =>
    change(
      () =>
        call(
          api.POST("/api/projects/{project_id}/stages/{position}/folders/hide", {
            params: { path },
            body: { row_version: staff.row_version, name: section },
          }),
        ),
      t("edit.sectionHidden", { name: section }),
    );
  const own = ownStorage(staff);
  const others = sections.filter((other) => other !== section).map((other) => other.toLocaleLowerCase());
  return (
    // In the section's title, which folds the section on a click, and in the
    // stage's form while "Editar etapa" is open: what happens here stays here.
    <span
      ref={menu}
      className={`menu section-menu${open === "menu" ? " is-open" : ""}`}
      onClick={(event) => menu.current?.contains(event.target as Node) && event.preventDefault()}
      onKeyDown={(event) => event.stopPropagation()}
      onSubmit={(event) => event.stopPropagation()}
    >
      <button
        type="button"
        className="section-menu__button"
        aria-haspopup="true"
        aria-expanded={open === "menu"}
        aria-label={t("edit.sectionActions", { section })}
        onClick={() => setOpen(open === "menu" ? false : "menu")}
      >
        <MoreIcon />
      </button>
      {open === "menu" && (
        <span className="menu__list" role="menu">
          <button type="button" role="menuitem" onClick={() => setOpen("rename")}>
            {t("edit.renameSection")}
          </button>
          <button type="button" role="menuitem" onClick={() => setOpen("hide")}>
            {t("edit.hideSection")}
            <small>{t(own ? "edit.hideSectionNoteOwn" : "edit.hideSectionNote")}</small>
          </button>
        </span>
      )}
      {open === "rename" && (
        <NameDialog
          title={t("edit.renameSection")}
          label={t("edit.sectionName")}
          initial={section}
          confirm={t("projectSettings.save")}
          maxLength={LIMITS.sectionName}
          problem={(name) => (others.includes(name.toLocaleLowerCase()) ? t("errors.folder_exists") : null)}
          busy={busy}
          onConfirm={(name) => void rename(name)}
          onCancel={() => setOpen(false)}
        />
      )}
      {open === "hide" && (
        <ConfirmDialog
          title={t("edit.hideSectionAsk", { section })}
          text={
            count
              ? t(own ? "edit.hideSectionMeansOwn" : "edit.hideSectionMeans", { count, section })
              : t(own ? "edit.hideSectionEmptyOwn" : "edit.hideSectionEmpty", { section })
          }
          note={own ? (count ? t("edit.hideSectionUndoOwn") : undefined) : t("edit.hideSectionUndo")}
          confirm={t("edit.hideSection")}
          busy={busy}
          onConfirm={() => void hide()}
          onCancel={() => setOpen(false)}
        />
      )}
    </span>
  );
}
