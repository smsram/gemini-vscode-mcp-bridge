import { Toaster as SonnerToaster } from "sonner";

export function Toaster(props) {
  return (
    <SonnerToaster
      theme="dark"
      position="bottom-right"
      closeButton
      toastOptions={{
        style: {
          background: "oklch(0.185 0.006 285.82)",
          border: "1px solid oklch(1 0 0 / 12%)",
          color: "oklch(0.985 0 0)",
        },
        className: "font-sans text-[13px]",
      }}
      {...props}
    />
  );
}
