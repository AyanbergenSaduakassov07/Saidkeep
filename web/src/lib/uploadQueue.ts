/**
 * Recordings confirmed while offline, kept in IndexedDB until the server accepts them.
 * Each carries who consented (server-issued ids) and a client upload id; logout empties the store.
 */
import { ApiError, api, type Session } from '@/lib/api';

export interface Account {
  orgId: string;
  userId: string | null;
}

export interface ConsentStamp {
  /** Who confirmed it. Never upload one person's recording into another's account. */
  account: Account | null;
  /** Sign-in generation at consent; logout or another account moves it on. */
  generation: number;
  /** Lets the server recognise a resend. */
  uploadId: string;
}

export interface UploadJob {
  file: File;
  title: string;
  note: string;
  language: string | null;
  stamp: ConsentStamp;
}

export interface QueuedUpload extends UploadJob {
  id: number;
}

/** The recording was confirmed by a session that has since ended, so it is not kept. */
export class SessionEndedError extends Error {}

export const QUEUE_EVENT = 'saidkeep:upload-queue';
const DB_NAME = 'saidkeep-uploads';
const STORE = 'uploads';
const META = 'meta';
const SESSION = 'session';
const SIGNED_IN_KEY = 'saidkeep:signed-in';

interface SessionRecord {
  generation: number;
  account: Account | null;
}

export const accountOf = (session: Session | undefined): Account | null =>
  session?.org_id ? { orgId: session.org_id, userId: session.user_id ?? null } : null;

const sameAccount = (a: Account | null, b: Account | null) =>
  a !== null && b !== null && a.orgId === b.orgId && a.userId === b.userId;

export function rememberSignedIn(signedIn: boolean) {
  try {
    if (signedIn) localStorage.setItem(SIGNED_IN_KEY, '1');
    else localStorage.removeItem(SIGNED_IN_KEY);
  } catch {
    // Storage blocked: no offline cold start.
  }
}

export function wasSignedIn(): boolean {
  try {
    return localStorage.getItem(SIGNED_IN_KEY) !== null;
  } catch {
    return false;
  }
}

/** One transaction over the queue and the session record, so tabs cannot interleave. */
async function transact<T>(
  mode: IDBTransactionMode,
  run: (uploads: IDBObjectStore, meta: IDBObjectStore) => () => T,
): Promise<T> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const open = indexedDB.open(DB_NAME, 1);
    open.onupgradeneeded = () => {
      open.result.createObjectStore(STORE, { autoIncrement: true });
      open.result.createObjectStore(META);
    };
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  try {
    return await new Promise<T>((resolve, reject) => {
      const transaction = db.transaction([STORE, META], mode);
      const result = run(transaction.objectStore(STORE), transaction.objectStore(META));
      // Resolve on commit, not on request success: a quota error aborts the transaction later.
      transaction.oncomplete = () => resolve(result());
      transaction.onabort = () => reject(transaction.error);
    });
  } finally {
    db.close();
  }
}

function withSession(meta: IDBObjectStore, then: (session: SessionRecord) => void) {
  const request = meta.get(SESSION);
  request.onsuccess = () =>
    then((request.result as SessionRecord | undefined) ?? { generation: 0, account: null });
}

const channel = 'BroadcastChannel' in window ? new BroadcastChannel(DB_NAME) : null;
const notify = () => window.dispatchEvent(new Event(QUEUE_EVENT));
channel?.addEventListener('message', notify);

function changed() {
  notify();
  channel?.postMessage('changed'); // other tabs; a channel never hears itself
}

export async function bindSession(account: Account): Promise<void> {
  await transact('readwrite', (_, meta) => {
    withSession(meta, (session) => {
      if (sameAccount(session.account, account)) return;
      meta.put({ generation: session.generation + 1, account }, SESSION);
    });
    return () => undefined;
  });
  changed();
}

/** Logout: every recording goes, and uploads still in flight may no longer queue. */
export async function endSession(): Promise<void> {
  await transact('readwrite', (uploads, meta) => {
    withSession(meta, (session) => {
      uploads.clear();
      meta.put({ generation: session.generation + 1, account: null }, SESSION);
    });
    return () => undefined;
  });
  changed();
}

/** Called when the user confirms consent; `account` is what this tab is signed in as. */
export async function captureConsent(account: Account | null): Promise<ConsentStamp> {
  // getRandomValues, unlike randomUUID, also works on a plain-http LAN address.
  const uploadId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, '0'),
  ).join('');
  try {
    const session = await transact('readonly', (_, meta) => {
      let found: SessionRecord = { generation: 0, account: null };
      withSession(meta, (record) => {
        found = record;
      });
      return () => found;
    });
    // Offline cold start has no session response; the stored account is the signed-in one.
    return { account: account ?? session.account, generation: session.generation, uploadId };
  } catch (error) {
    console.warn('Upload queue unavailable', error); // online uploads still work
    return { account, generation: -1, uploadId };
  }
}

export async function enqueueUpload(job: UploadJob): Promise<void> {
  const added = await transact('readwrite', (uploads, meta) => {
    let ok = false;
    withSession(meta, (session) => {
      ok =
        session.generation === job.stamp.generation &&
        sameAccount(session.account, job.stamp.account);
      if (ok) uploads.add(job);
    });
    return () => ok;
  });
  if (!added) throw new SessionEndedError();
  // Ask the browser not to evict unsent audio under storage pressure.
  void navigator.storage?.persist?.();
  changed();
}

/** The signed-in account's jobs, keys and values read together. */
export function listQueued(): Promise<QueuedUpload[]> {
  return transact('readonly', (uploads, meta) => {
    const items: QueuedUpload[] = [];
    withSession(meta, (session) => {
      const request = uploads.openCursor();
      request.onsuccess = () => {
        const cursor = request.result;
        if (!cursor) return;
        const job = cursor.value as UploadJob;
        if (sameAccount(job.stamp.account, session.account)) {
          items.push({ ...job, id: cursor.key as number });
        }
        cursor.continue();
      };
    });
    return () => items;
  });
}

export const countQueued = (): Promise<number> =>
  transact('readonly', (uploads) => {
    const request = uploads.count();
    return () => request.result;
  });

export async function removeQueued(id: number): Promise<void> {
  await transact('readwrite', (uploads) => {
    uploads.delete(id);
    return () => undefined;
  });
  changed();
}

export interface FlushResult {
  sent: number;
  /** Why something is still queued, when the server (not the network) refused it. */
  error: string | null;
}

async function sendAll(): Promise<FlushResult> {
  let sent = 0;
  let error: string | null = null;
  const tried = new Set<number>();
  // Re-read before each send so a logout or discard mid-flush is respected.
  for (;;) {
    if (!navigator.onLine) break;
    const item = (await listQueued()).find(({ id }) => !tried.has(id));
    if (!item) break;
    tried.add(item.id);
    try {
      await api.uploadMeeting(item.file, item.title, item.note, item.language, item.stamp);
    } catch (caught) {
      if (caught instanceof TypeError) break; // still no network
      error = caught instanceof Error ? caught.message : String(caught);
      // Session gone or rate limited: the rest would fail too. Anything else is about this file.
      if (caught instanceof ApiError && (caught.status === 401 || caught.status === 429)) break;
      continue;
    }
    await removeQueued(item.id);
    sent += 1;
  }
  return { sent, error };
}

let running: Promise<FlushResult> | null = null;

/** One sender at a time, across tabs where the Web Locks API exists. */
export function flushQueue(): Promise<FlushResult> {
  running ??= (
    navigator.locks ? navigator.locks.request(STORE, sendAll) : sendAll()
  ).finally(() => {
    running = null;
  }) as Promise<FlushResult>;
  return running;
}
