import { apiClient } from "./apiClient";
import type { components } from "./generated";

type MeOut = components["schemas"]["MeOut"];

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
