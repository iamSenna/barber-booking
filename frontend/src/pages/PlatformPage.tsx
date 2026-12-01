export function PlatformPage({ message }: { message?: string }) {
  return (
    <section className="card">
      <h1>Agendamento para barbearias</h1>
      <p>{message ?? "Este endereço é da plataforma. Abra o link da sua barbearia para agendar."}</p>
      <p className="muted">
        Exemplo: <code>ryu.{window.location.host}</code>
      </p>
    </section>
  );
}
