import { useCallback, useEffect, useState } from "react";

import { ApiFailure, messageOf } from "./api";

export type Loaded<T> =
  | { status: "loading" }
  /** `code` é o da API (`ApiFailure.code`); sem ele, foi rede ou algo inesperado. */
  | { status: "error"; message: string; code: string | undefined }
  | { status: "ready"; data: T };

interface Settled<T> {
  load: () => Promise<T>;
  attempt: number;
  value: Loaded<T>;
}

/** Carrega `load()` e recarrega quando a função muda (passe uma `useCallback`) ou em
 *  `retry()`. "Carregando" é derivado (resultado de outra função ou tentativa não conta),
 *  então o efeito só grava estado quando a resposta chega. `replace()` troca o dado pronto,
 *  para uma ação (cancelar, remarcar) mostrar a resposta sem recarregar. */
export function useLoader<T>(load: () => Promise<T>) {
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);

  useEffect(() => {
    let alive = true;
    load()
      .then((data) => {
        if (alive) setSettled({ load, attempt, value: { status: "ready", data } });
      })
      .catch((error: unknown) => {
        if (alive) {
          const code = error instanceof ApiFailure ? error.code : undefined;
          const value: Loaded<T> = { status: "error", message: messageOf(error), code };
          setSettled({ load, attempt, value });
        }
      });
    return () => {
      alive = false;
    };
  }, [load, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  const replace = useCallback(
    (data: T) => setSettled({ load, attempt, value: { status: "ready", data } }),
    [load, attempt],
  );

  const current: Loaded<T> =
    settled && settled.load === load && settled.attempt === attempt
      ? settled.value
      : { status: "loading" };
  return { state: current, retry, replace };
}
