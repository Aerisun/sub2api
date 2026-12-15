import { useId } from "react";
import { Sparkles } from "lucide-react";
import { modelProfile } from "./model-settings";
import { providerIcons } from "./provider-icons";

export function BrandIcon({ model }: { model?: string }) {
  const gradient = useId();
  const { color } = modelProfile(model);
  const icon = color === "other" ? undefined : providerIcons[color];
  return (
    <span className={`brand-mark ${color}`} aria-hidden="true">
      {icon ? (
        <svg
          viewBox={icon.viewBox ?? "0 0 24 24"}
          fill={color === "gemini" ? `url(#${gradient})` : icon.color}
          fillRule="evenodd"
          focusable="false"
        >
          {color === "gemini" && (
            <defs>
              <linearGradient id={gradient} x1="0" y1="1" x2="0.85" y2="0.15">
                <stop stopColor="#F66E89" />
                <stop offset="0.38" stopColor="#A279F8" />
                <stop offset="0.67" stopColor="#5788FF" />
                <stop offset="1" stopColor="#54CEFF" />
              </linearGradient>
            </defs>
          )}
          {icon.paths.map((path, index) => <path key={index} d={path} />)}
        </svg>
      ) : <Sparkles />}
    </span>
  );
}
