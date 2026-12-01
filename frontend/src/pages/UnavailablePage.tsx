// Host de barbearia que não dá para servir: inexistente/inativa, ou API fora do ar.
// Nunca a mensagem da plataforma: quem chegou aqui veio por um link de barbearia.
export function UnavailablePage({ kind, message }: { kind: "not-found" | "error"; message?: string }) {
  if (kind === "not-found") {
    return (
      <section className="card">
        <h1>Barbearia não encontrada</h1>
        <p>
          Não existe barbearia ativa em <code>{window.location.host}</code>. Confira o link que
          você recebeu.
        </p>
      </section>
    );
  }
  return (
    <section className="card">
      <h1>Indisponível agora</h1>
      <p>{message ?? "Não deu para carregar a barbearia."}</p>
      <button type="button" className="button" onClick={() => window.location.reload()}>
        Tentar de novo
      </button>
    </section>
  );
}
