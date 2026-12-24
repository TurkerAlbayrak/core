import { useMutation } from "@tanstack/react-query";
import type { SubmitEvent } from "react";
import { Link, useLocation } from "react-router";

import { fieldErrors } from "../../api/errors";
import { signIn } from "../../api/session";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { formText } from "../../lib/form";
import { AuthLayout } from "./AuthLayout";

export function LoginPage() {
  const location = useLocation();
  const login = useMutation({ mutationFn: signIn });
  const errors = fieldErrors(login.error);

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    login.mutate({ email: formText(form, "email"), password: formText(form, "password") });
  }

  return (
    <AuthLayout title="Giriş yap">
      <form onSubmit={submit} className="grid gap-4">
        <FormError error={login.error} />
        <Field
          label="E-posta"
          name="email"
          type="email"
          autoComplete="username"
          required
          error={errors.email}
        />
        <Field
          label="Parola"
          name="password"
          type="password"
          autoComplete="current-password"
          required
          error={errors.password}
        />
        <Button type="submit" disabled={login.isPending}>
          {login.isPending ? "Giriş yapılıyor…" : "Giriş yap"}
        </Button>
      </form>
      <p className="text-sm text-muted">
        Hesabınız yok mu?{" "}
        <Link to="/register" state={location.state as unknown} className="text-accent underline">
          Kayıt olun
        </Link>
      </p>
    </AuthLayout>
  );
}
