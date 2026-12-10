import type { ReactNode } from "react";

/** Campo de formulário com o rótulo e, se houver, a frase de erro que a API deu para ele. */
export function Field({
  label,
  error,
  children,
}: {
  label: string;
  error?: string;
  children: ReactNode;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {error && <small className="field__error">{error}</small>}
    </label>
  );
}
