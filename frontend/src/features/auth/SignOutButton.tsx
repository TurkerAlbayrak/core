import { useMutation } from "@tanstack/react-query";

import { signOut } from "../../api/session";
import { Button } from "../../components/Button";

export function SignOutButton() {
  const logout = useMutation({ mutationFn: signOut });
  return (
    <>
      <Button
        variant="quiet"
        disabled={logout.isPending}
        onClick={() => {
          logout.mutate();
        }}
      >
        Çıkış yap
      </Button>
      {logout.isError && (
        <p role="alert" className="text-sm text-danger">
          Çıkış yapılamadı, tekrar deneyin.
        </p>
      )}
    </>
  );
}
