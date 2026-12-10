import { loadCatalog, type Catalog } from "./api";
import { useLoader, type Loaded } from "./useLoader";

/** Serviços e profissionais ativos da barbearia (listas públicas), com "tentar de novo". */
export function useCatalog(): { state: Loaded<Catalog>; retry: () => void } {
  // `loadCatalog` é uma função do módulo: estável, então carrega uma vez por montagem.
  const { state, retry } = useLoader(loadCatalog);
  return { state, retry };
}
