import { setTheme, useTheme } from "../lib/theme";
import { Button } from "./Button";

export function ThemeToggle() {
  const next = useTheme() === "dark" ? "light" : "dark";
  return (
    <Button
      variant="quiet"
      onClick={() => {
        setTheme(next);
      }}
    >
      {next === "dark" ? "Koyu tema" : "Açık tema"}
    </Button>
  );
}
