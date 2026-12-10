interface Props {
  labels: string[];
  current: number; // índice em `labels`
}

/** Barra "Passo N de M · Nome" do protótipo: o cliente sabe quanto falta. */
export function Steps({ labels, current }: Props) {
  const label = labels[current] ?? "";
  return (
    <div className="steps" aria-label={`Passo ${current + 1} de ${labels.length}: ${label}`}>
      <ol className="steps__track" aria-hidden="true">
        {labels.map((name, i) => (
          <li key={name} className={i <= current ? "steps__dot steps__dot--done" : "steps__dot"} />
        ))}
      </ol>
      <p className="steps__label">
        Passo {current + 1} de {labels.length} · {label}
      </p>
    </div>
  );
}
