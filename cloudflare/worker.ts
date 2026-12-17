import { Container, getContainer } from "@cloudflare/containers";

export interface Env {
  LECTUREFORGE: DurableObjectNamespace<LectureForgeContainer>;
  // Required remote OAuth/OIDC secrets (set via `npx wrangler secret put ...`)
  LECTUREFORGE_PUBLIC_URL: string;
  LECTUREFORGE_AUTH_ISSUER: string;
  LECTUREFORGE_AUTH_JWKS_URL: string;
  LECTUREFORGE_AUTH_AUDIENCE: string;
  // Recommended signing secret for short-lived `/download/{token}` links
  LECTUREFORGE_DOWNLOAD_SECRET?: string;
  // Optional overrides
  LECTUREFORGE_AUTH_ALGORITHMS?: string;
  LECTUREFORGE_AUTH_SCOPES?: string;
  LECTUREFORGE_DOWNLOAD_BASE_URL?: string;
  LECTUREFORGE_DEFAULT_AUTHOR?: string;
}

function buildContainerEnv(env: Env): Record<string, string> {
  const vars: Record<string, string> = {
    HOST: "0.0.0.0",
    PORT: "8000",
    LECTUREFORGE_DATA_DIR: "/data",
  };

  const keys: ReadonlyArray<Exclude<keyof Env, "LECTUREFORGE">> = [
    "LECTUREFORGE_PUBLIC_URL",
    "LECTUREFORGE_AUTH_ISSUER",
    "LECTUREFORGE_AUTH_JWKS_URL",
    "LECTUREFORGE_AUTH_AUDIENCE",
    "LECTUREFORGE_DOWNLOAD_SECRET",
    "LECTUREFORGE_AUTH_ALGORITHMS",
    "LECTUREFORGE_AUTH_SCOPES",
    "LECTUREFORGE_DOWNLOAD_BASE_URL",
    "LECTUREFORGE_DEFAULT_AUTHOR",
  ];

  for (const key of keys) {
    const value = env[key];
    if (typeof value === "string" && value.trim().length > 0) {
      vars[key] = value.trim();
    }
  }

  return vars;
}

export class LectureForgeContainer extends Container<Env> {
  defaultPort = 8000;
  sleepAfter = "15m";

  constructor(ctx: ConstructorParameters<typeof Container<Env>>[0], env: Env) {
    super(ctx, env);
    this.envVars = buildContainerEnv(env);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const container = getContainer(env.LECTUREFORGE, "default");
    return container.fetch(request);
  },
};
