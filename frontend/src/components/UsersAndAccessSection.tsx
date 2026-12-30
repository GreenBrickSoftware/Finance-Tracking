import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  Check,
  Copy,
  KeyRound,
  Link2,
  Mail,
  Trash2,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type {
  MemberRole,
  UserResponse,
  WorkspaceInviteCreateResponse,
  WorkspaceInviteResponse,
} from "../types/api";
import { formatDate } from "../utils/format";

interface UsersAndAccessSectionProps {
  currentUser: UserResponse;
}

const ROLE_LABELS: Record<UserResponse["role"], string> = {
  owner: "Owner",
  full: "Full",
  read_only: "Read Only",
};

const ROLE_BADGE_CLASSES: Record<UserResponse["role"], string> = {
  owner:
    "bg-emerald-500/15 text-emerald-700 ring-1 ring-emerald-500/25 dark:text-emerald-300",
  full: "bg-sky-500/15 text-sky-700 ring-1 ring-sky-500/25 dark:text-sky-300",
  read_only:
    "bg-amber-500/15 text-amber-700 ring-1 ring-amber-500/25 dark:text-amber-300",
};

const INVITE_STATUS_CLASSES: Record<WorkspaceInviteResponse["status"], string> = {
  pending: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
  accepted: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  revoked: "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400",
  expired: "bg-rose-500/15 text-rose-700 dark:text-rose-300",
};

export function UsersAndAccessSection({ currentUser }: UsersAndAccessSectionProps) {
  const [members, setMembers] = useState<UserResponse[]>([]);
  const [invites, setInvites] = useState<WorkspaceInviteResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Direct create user form
  const [newUsername, setNewUsername] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<MemberRole>("read_only");
  const [creatingMember, setCreatingMember] = useState(false);

  // Invite form
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<MemberRole>("read_only");
  const [inviteDays, setInviteDays] = useState(7);
  const [inviteSendEmail, setInviteSendEmail] = useState(true);
  const [creatingInvite, setCreatingInvite] = useState(false);
  const [latestInvite, setLatestInvite] = useState<WorkspaceInviteCreateResponse | null>(null);
  const [copiedUrl, setCopiedUrl] = useState(false);

  // Member password reset state
  const [resetMemberId, setResetMemberId] = useState<number | null>(null);
  const [resetPassword, setResetPassword] = useState("");
  const [savingMemberId, setSavingMemberId] = useState<number | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [memberList, inviteList] = await Promise.all([
        api.listWorkspaceMembers(),
        api.listWorkspaceInvites(),
      ]);
      setMembers(memberList);
      setInvites(inviteList);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to load workspace users and invites."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  async function handleCreateMember(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    setCreatingMember(true);
    try {
      const created = await api.createWorkspaceMember({
        username: newUsername.trim(),
        email: newEmail.trim(),
        password: newPassword,
        role: newRole,
      });
      setMembers((prev) => [...prev, created]);
      setNewUsername("");
      setNewEmail("");
      setNewPassword("");
      setNewRole("read_only");
      setStatusMsg(`Created user "${created.username}" with ${ROLE_LABELS[created.role]} access.`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to create user.");
    } finally {
      setCreatingMember(false);
    }
  }

  async function handleRoleChange(member: UserResponse, nextRole: MemberRole) {
    setErrorMsg(null);
    setStatusMsg(null);
    setSavingMemberId(member.id);
    try {
      const updated = await api.updateWorkspaceMember(member.id, { role: nextRole });
      setMembers((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
      setStatusMsg(`Updated "${updated.username}" to ${ROLE_LABELS[updated.role]}.`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to update role.");
    } finally {
      setSavingMemberId(null);
    }
  }

  async function handleResetPassword(member: UserResponse, event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    setSavingMemberId(member.id);
    try {
      await api.updateWorkspaceMember(member.id, { password: resetPassword });
      setResetMemberId(null);
      setResetPassword("");
      setStatusMsg(`Password reset for "${member.username}".`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to reset password.");
    } finally {
      setSavingMemberId(null);
    }
  }

  async function handleRemoveMember(member: UserResponse) {
    setErrorMsg(null);
    setStatusMsg(null);
    setSavingMemberId(member.id);
    try {
      await api.deleteWorkspaceMember(member.id);
      setMembers((prev) => prev.filter((m) => m.id !== member.id));
      setStatusMsg(`Removed "${member.username}" from this workspace.`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to remove member.");
    } finally {
      setSavingMemberId(null);
    }
  }

  async function handleCreateInvite(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    setCopiedUrl(false);
    setCreatingInvite(true);
    try {
      const created = await api.createWorkspaceInvite({
        email: inviteEmail.trim(),
        role: inviteRole,
        expires_in_days: inviteDays,
        send_email: inviteSendEmail,
      });
      setLatestInvite(created);
      setInvites((prev) => [created, ...prev]);
      setInviteEmail("");
      setStatusMsg(
        created.email_sent
          ? `Invite created and emailed to ${created.email}.`
          : `Invite link created for ${created.email}. Copy it below to share.`
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to create invite.");
    } finally {
      setCreatingInvite(false);
    }
  }

  async function handleRevokeInvite(invite: WorkspaceInviteResponse) {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.revokeWorkspaceInvite(invite.id);
      setInvites((prev) =>
        prev.map((inv) =>
          inv.id === invite.id
            ? { ...inv, status: "revoked", revoked_at: new Date().toISOString() }
            : inv
        )
      );
      setStatusMsg(`Revoked invitation for ${invite.email}.`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to revoke invitation.");
    }
  }

  async function handleCopyInviteUrl(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedUrl(true);
      setTimeout(() => setCopiedUrl(false), 2000);
    } catch {
      setCopiedUrl(false);
    }
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-5 flex items-center gap-2.5">
        <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
          <Users className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            Users &amp; Access
          </h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Share this workspace with <span className="font-medium">Full</span> (edit financial
            data) or <span className="font-medium">Read Only</span> members. Only{" "}
            <span className="font-medium">Owner</span> can manage users, backups, and email alerts.
          </p>
        </div>
      </div>

      {errorMsg && (
        <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div className="mb-4 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          {statusMsg}
        </div>
      )}

      {/* Members Table */}
      <div className="mb-6">
        <h3 className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
          Workspace Members ({members.length})
        </h3>
        {loading ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">Loading members...</p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">User</th>
                  <th className="px-4 py-2.5 font-medium">Role</th>
                  <th className="px-4 py-2.5 font-medium">Added</th>
                  <th className="px-4 py-2.5 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {members.map((member) => {
                  const isOwner = member.id === currentUser.id || member.role === "owner";
                  const busy = savingMemberId === member.id;
                  return (
                    <tr key={member.id} className="bg-white dark:bg-slate-900">
                      <td className="px-4 py-3">
                        <p className="font-medium text-slate-900 dark:text-white">
                          {member.username}
                          {member.id === currentUser.id && (
                            <span className="ml-1.5 text-xs font-normal text-slate-400">(you)</span>
                          )}
                        </p>
                        <p className="text-xs text-slate-500 dark:text-slate-400">{member.email}</p>
                        {resetMemberId === member.id && (
                          <form
                            onSubmit={(e) => void handleResetPassword(member, e)}
                            className="mt-2 flex flex-wrap items-center gap-2"
                          >
                            <input
                              type="password"
                              required
                              minLength={8}
                              placeholder="New password (min 8 chars)"
                              value={resetPassword}
                              onChange={(e) => setResetPassword(e.target.value)}
                              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                            />
                            <button
                              type="submit"
                              disabled={busy}
                              className="rounded-lg bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-60"
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setResetMemberId(null);
                                setResetPassword("");
                              }}
                              className="inline-flex items-center rounded-lg border border-slate-300 px-2 py-1 text-xs text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300"
                            >
                              <X className="h-3 w-3" />
                            </button>
                          </form>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {isOwner ? (
                          <span
                            className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${ROLE_BADGE_CLASSES.owner}`}
                          >
                            {ROLE_LABELS.owner}
                          </span>
                        ) : (
                          <select
                            aria-label={`Role for ${member.username}`}
                            disabled={busy}
                            value={member.role}
                            onChange={(e) =>
                              void handleRoleChange(member, e.target.value as MemberRole)
                            }
                            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-900 outline-none focus:border-emerald-500 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                          >
                            <option value="full">Full</option>
                            <option value="read_only">Read Only</option>
                          </select>
                        )}
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-500 dark:text-slate-400">
                        {formatDate(member.created_at)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {!isOwner && (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              disabled={busy}
                              title="Reset password"
                              onClick={() => {
                                setResetMemberId(member.id);
                                setResetPassword("");
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                            >
                              <KeyRound className="h-3.5 w-3.5" />
                              Reset
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              title="Remove member"
                              onClick={() => void handleRemoveMember(member)}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-600 hover:bg-rose-50 disabled:opacity-60 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/40"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              Remove
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Add User & Invite Link Forms */}
      <div className="grid gap-6 lg:grid-cols-2">
        {/* Direct Add User */}
        <form
          onSubmit={(e) => void handleCreateMember(e)}
          className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-950/50"
        >
          <div className="flex items-center gap-2">
            <UserPlus className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
              Add User Directly
            </h3>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <input
              type="text"
              required
              minLength={3}
              placeholder="Username"
              value={newUsername}
              onChange={(e) => setNewUsername(e.target.value)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            />
            <input
              type="email"
              required
              placeholder="Email address"
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <input
              type="password"
              required
              minLength={8}
              placeholder="Initial password (min 8)"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            />
            <select
              aria-label="New user role"
              value={newRole}
              onChange={(e) => setNewRole(e.target.value as MemberRole)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            >
              <option value="read_only">Read Only</option>
              <option value="full">Full Access</option>
            </select>
          </div>
          <button
            type="submit"
            disabled={creatingMember}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
          >
            <UserPlus className="h-4 w-4" />
            {creatingMember ? "Creating..." : "Create User"}
          </button>
        </form>

        {/* Invite by Link / Email */}
        <form
          onSubmit={(e) => void handleCreateInvite(e)}
          className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-950/50"
        >
          <div className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-sky-600 dark:text-sky-400" />
            <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
              Invite by Link or Email
            </h3>
          </div>
          <input
            type="email"
            required
            placeholder="Recipient email address"
            value={inviteEmail}
            onChange={(e) => setInviteEmail(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <select
              aria-label="Invite role"
              value={inviteRole}
              onChange={(e) => setInviteRole(e.target.value as MemberRole)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            >
              <option value="read_only">Read Only</option>
              <option value="full">Full Access</option>
            </select>
            <input
              type="number"
              min={1}
              max={30}
              aria-label="Invite expires in days"
              value={inviteDays}
              onChange={(e) => setInviteDays(Number(e.target.value) || 7)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            />
          </div>
          <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={inviteSendEmail}
              onChange={(e) => setInviteSendEmail(e.target.checked)}
              className="rounded border-slate-300 text-emerald-600 focus:ring-emerald-500"
            />
            <Mail className="h-3.5 w-3.5" />
            Send invite email automatically (uses SMTP settings if configured)
          </label>
          <button
            type="submit"
            disabled={creatingInvite}
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-sky-500 disabled:opacity-60"
          >
            <Link2 className="h-4 w-4" />
            {creatingInvite ? "Creating..." : "Create Invite Link"}
          </button>
        </form>
      </div>

      {/* One-time Invite Link Display */}
      {latestInvite && (
        <div className="mt-4 rounded-xl border border-sky-500/30 bg-sky-50/70 p-4 dark:bg-sky-950/30">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-sky-800 dark:text-sky-200">
              One-Time Invite Link for {latestInvite.email} ({ROLE_LABELS[latestInvite.role]})
            </p>
            <button
              type="button"
              onClick={() => setLatestInvite(null)}
              aria-label="Dismiss invite link"
              className="text-sky-700 hover:text-sky-900 dark:text-sky-300"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              type="text"
              readOnly
              value={latestInvite.invite_url}
              className="flex-1 rounded-lg border border-sky-300 bg-white px-3 py-1.5 font-mono text-xs text-slate-800 dark:border-sky-500/30 dark:bg-slate-950 dark:text-slate-100"
            />
            <button
              type="button"
              onClick={() => void handleCopyInviteUrl(latestInvite.invite_url)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
            >
              {copiedUrl ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedUrl ? "Copied" : "Copy Link"}
            </button>
          </div>
          {latestInvite.email_error && (
            <p className="mt-1.5 text-xs text-amber-700 dark:text-amber-300">
              Email note: {latestInvite.email_error}
            </p>
          )}
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
            Save or share this link now—raw tokens are not stored and cannot be displayed again.
          </p>
        </div>
      )}

      {/* Invitations History */}
      {invites.length > 0 && (
        <div className="mt-6">
          <h3 className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Invitations ({invites.length})
          </h3>
          <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
            <table className="w-full text-left text-sm">
              <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500 dark:bg-slate-950/60 dark:text-slate-400">
                <tr>
                  <th className="px-4 py-2 font-medium">Email</th>
                  <th className="px-4 py-2 font-medium">Role</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="px-4 py-2 font-medium">Expires</th>
                  <th className="px-4 py-2 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {invites.map((invite) => (
                  <tr key={invite.id} className="bg-white dark:bg-slate-900">
                    <td className="px-4 py-2.5 text-xs font-medium text-slate-900 dark:text-white">
                      {invite.email}
                    </td>
                    <td className="px-4 py-2.5 text-xs text-slate-600 dark:text-slate-300">
                      {ROLE_LABELS[invite.role]}
                    </td>
                    <td className="px-4 py-2.5">
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold capitalize ${INVITE_STATUS_CLASSES[invite.status]}`}
                      >
                        {invite.status}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-xs text-slate-500 dark:text-slate-400">
                      {formatDate(invite.expires_at)}
                    </td>
                    <td className="px-4 py-2.5 text-right">
                      {invite.status === "pending" && (
                        <button
                          type="button"
                          onClick={() => void handleRevokeInvite(invite)}
                          className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-600 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/40"
                        >
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
