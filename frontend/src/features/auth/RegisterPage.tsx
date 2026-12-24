import { useMutation } from "@tanstack/react-query";
import type { SubmitEvent } from "react";
import { Link, useLocation } from "react-router";

import { fieldErrors } from "../../api/errors";
import { register } from "../../api/session";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { formText } from "../../lib/form";
import { AuthLayout } from "./AuthLayout";

export function RegisterPage() {
  const location = useLocation();
  const signUp = useMutation({ mutationFn: register });
  const errors = fieldErrors(signUp.error);

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    signUp.mutate({
      display_name: formText(form, "display_name"),
      email: formText(form, "email"),
      password: formText(form, "password"),
    });
  }

  return (
    <AuthLayout title="Hesap oluştur">
      <form onSubmit={submit} className="grid gap-4">
        <FormError error={signUp.error} />
        <Field
          label="Ad soyad"
          name="display_name"
          autoComplete="name"
          required
          maxLength={100}
          error={errors.display_name}
        />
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
          autoComplete="new-password"
          required
          minLength={8}
          maxLength={128}
          hint="En az 8 karakter"
          error={errors.password}
        />
        <Button type="submit" disabled={signUp.isPending}>
          {signUp.isPending ? "Hesap oluşturuluyor…" : "Hesap oluştur"}
        </Button>
      </form>
      <p className="text-sm text-muted">
        Hesabınız var mı?{" "}
        <Link to="/login" state={location.state as unknown} className="text-accent underline">
          Giriş yapın
        </Link>
      </p>
    </AuthLayout>
  );
}
