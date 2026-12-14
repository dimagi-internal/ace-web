import { apiClient } from "./apiClient";
import type { components } from "./generated";
import type { CliAuthPromoteResult, CliAuthStatus } from "./types.ws";

type MeOut = components["schemas"]["MeOut"];

export const cliAuthStatus = async (): Promise<CliAuthStatus> => {
  const { data, error } = await apiClient.GET("/api/auth/cli/status");
  if (error) throw new Error((error as { title?: string }).title || "Failed to get CLI auth status");
  // data is typed as CliAuthStatusOut; v2 uses global_ to avoid Python keyword clash
  return {
    authenticated: data.authenticated,
    user: data.user as { has_blob: boolean; token_prefix: string | null },
    global: (data.global_ ?? (data as unknown as { global: { has_blob: boolean } }).global) as { has_blob: boolean },
  };
};

export const promoteCliAuthToGlobal = async (): Promise<CliAuthPromoteResult> => {
  // openapi-fetch CONSUMES the body to build `data` (dist/index.mjs) and never
  // clones, so `response.json()` here throws "body stream already read" on every
  // call. Use the parsed `data`. Same defect as useCanopyStatus — see #749.
  const { data: body, error, response } = await apiClient.POST(
    "/api/auth/cli/promote" as never, {} as never);
  if (!response.ok || error || !body) throw new Error(`Promote failed: ${response.status}`);
  const data = body as CliAuthPromoteResult;
  return data;
};

export interface CurrentUser {
  user_id: number;
  email: string;
  display_name: string;
}

export const getCurrentUser = async (): Promise<CurrentUser> => {
  const { data, response } = await apiClient.GET("/api/auth/me");
  if (data) {
    const out: MeOut = data as MeOut;
    return { user_id: out.id, email: out.email, display_name: out.display_name };
  }
  // The `content?: never` fallback for some schema versions. It can no longer
  // read the body — openapi-fetch already consumed it — so there is nothing to
  // parse and a second read would throw a confusing TypeError instead of saying
  // what went wrong. If `data` was empty, that IS the failure.
  throw new Error(`me: API client parsed no body (status ${response.status})`);
};
