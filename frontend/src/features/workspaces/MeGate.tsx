import { Outlet, useOutletContext } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { Notice } from "../../components/Notice";
import { type Me, useMe } from "./queries";

/** Load the user once for all signed-in pages; they read it with `useLoadedMe`. */
export function MeGate() {
  const me = useMe();
  if (me.data) return <Outlet context={me.data} />;
  if (me.isPending) return <Notice title="Yükleniyor…" />;
  return (
    <Notice title={errorMessage(me.error)}>
      <Button onClick={() => void me.refetch()}>Tekrar dene</Button>
    </Notice>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useLoadedMe(): Me {
  return useOutletContext<Me>();
}
