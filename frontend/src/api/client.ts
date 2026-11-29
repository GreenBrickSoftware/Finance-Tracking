import type {
  AuthConfigResponse,
  HealthResponse,
  MessageResponse,
  PasswordChangeRequest,
  UserLoginRequest,
  UserRegisterRequest,
  UserResponse,
} from "../types/api";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (typeof body.detail === "string") {
        message = body.detail;
      }
    } catch {
      // Ignore JSON parse error for non-JSON error responses.
    }
    throw new ApiError(response.status, message);
  }

  return (await response.json()) as T;
}

export const api = {
  getHealth: () => requestJson<HealthResponse>("/health"),
  getAuthConfig: () => requestJson<AuthConfigResponse>("/api/auth/config"),
  register: (payload: UserRegisterRequest) =>
    requestJson<UserResponse>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  login: (payload: UserLoginRequest) =>
    requestJson<UserResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  logout: () =>
    requestJson<MessageResponse>("/api/auth/logout", {
      method: "POST",
    }),
  getMe: () => requestJson<UserResponse>("/api/auth/me"),
  updatePassword: (payload: PasswordChangeRequest) =>
    requestJson<MessageResponse>("/api/users/password", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteAccount: () =>
    requestJson<MessageResponse>("/api/users/me", {
      method: "DELETE",
    }),
  getExportUrl: (format: "json" | "csv") => `/api/users/export?format=${format}`,
};
