//! The `rub` command tree (clap), generated once from the Python typer app (`rubban.cli`) so
//! names, options, defaults and help keys match; edited by hand since.
use std::path::PathBuf;

use clap::{Args, Parser, Subcommand};

use crate::common::h;

#[derive(Args, Debug)]
pub struct Init {
    #[arg(help = h("cli:help.arg_root"), value_name = "ROOT", default_value = ".")]
    pub root: PathBuf,
    #[arg(help = h("cli:help.option_name"), long = "name")]
    pub name: Option<String>,
    #[arg(help = h("cli:help.option_from"), long = "from")]
    pub from_file: Option<PathBuf>,
    #[arg(help = h("cli:help.option_all_candidates"), long = "all")]
    pub show_all: bool,
    #[arg(help = h("cli:help.option_init_lead_folder"), long = "lead-folder")]
    pub lead_folder: Option<PathBuf>,
    #[arg(help = h("cli:help.option_overlap_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct Up {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_no_lead"), long = "no-lead")]
    pub no_lead: bool,
    #[arg(help = h("cli:help.option_only"), long = "only", action = clap::ArgAction::Append)]
    pub only: Vec<String>,
    #[arg(help = h("cli:help.option_resume_last"), long = "resume-last")]
    pub resume_last: bool,
    #[arg(help = h("cli:help.option_all_members"), long = "all-members")]
    pub all_members: bool,
}

#[derive(Args, Debug)]
pub struct Status_ {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_show_config"), long = "show-config")]
    pub show_config: bool,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
    #[arg(help = h("cli:help.option_status_all"), long = "all")]
    pub all_projects: bool,
    #[arg(help = h("cli:help.option_status_ended"), long = "ended")]
    pub show_ended: bool,
}

#[derive(Args, Debug)]
pub struct Attach {
    #[arg(help = h("cli:help.arg_member"), value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct Down {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_keep_service"), long = "keep-service")]
    pub keep_service: bool,
    #[arg(help = h("cli:help.option_down_all"), long = "all")]
    pub all_projects: bool,
    #[arg(help = h("cli:help.option_down_board"), long = "board")]
    pub board: bool,
}

#[derive(Args, Debug)]
pub struct Serve {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_detach"), long = "detach")]
    pub detach: bool,
}

#[derive(Args, Debug)]
pub struct Doctor {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct PurgeRemoved {
}

#[derive(Args, Debug)]
pub struct Reset {
}

#[derive(Args, Debug)]
pub struct MemberAdd {
    #[arg(value_name = "PATH")]
    pub path: PathBuf,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct MemberEdit {
    #[arg(value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct MemberRm {
    #[arg(value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_clear_records"), long = "clear-records")]
    pub clear_records: bool,
}

#[derive(Args, Debug)]
pub struct MemberRename {
    #[arg(value_name = "OLD")]
    pub old: String,
    #[arg(value_name = "NEW")]
    pub new: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct MemberArchive {
    #[arg(value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct MemberRestore {
    #[arg(value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_overlap_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct MemberRelocate {
    #[arg(value_name = "NAME")]
    pub name: String,
    #[arg(value_name = "PATH")]
    pub path: PathBuf,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_overlap_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct MemberRefresh {
    #[arg(value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct MemberSet {
    #[arg(help = h("cli:help.arg_member"), value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_member_brief"), long = "brief")]
    pub brief: Option<String>,
    #[arg(help = h("cli:help.option_member_worktrees"), long = "worktrees")]
    pub worktrees: Option<String>,
    #[arg(help = h("cli:help.option_member_remote_control"), long = "remote-control")]
    pub remote_control: Option<String>,
}

#[derive(Args, Debug)]
pub struct MemberRescan {
    #[arg(long = "name")]
    pub name: Option<String>,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Subcommand, Debug)]
pub enum MemberCmd {
    #[command(name = "add", about = h("cli:help.member_add"))]
    Add(MemberAdd),
    #[command(name = "edit", about = h("cli:help.member_edit"))]
    Edit(MemberEdit),
    #[command(name = "rm", about = h("cli:help.member_rm"))]
    Rm(MemberRm),
    #[command(name = "rename", about = h("cli:help.member_rename"))]
    Rename(MemberRename),
    #[command(name = "archive", about = h("cli:help.member_archive"))]
    Archive(MemberArchive),
    #[command(name = "restore", about = h("cli:help.member_restore"))]
    Restore(MemberRestore),
    #[command(name = "relocate", about = h("cli:help.member_relocate"))]
    Relocate(MemberRelocate),
    #[command(name = "refresh", about = h("cli:help.member_refresh"))]
    Refresh(MemberRefresh),
    #[command(name = "set", about = h("cli:help.member_set"))]
    Set(MemberSet),
    #[command(name = "rescan", about = h("cli:help.member_rescan"))]
    Rescan(MemberRescan),
}

#[derive(Args, Debug)]
pub struct MemberArgs {
    #[command(subcommand)]
    pub cmd: MemberCmd,
}

#[derive(Args, Debug)]
pub struct WorkspaceShow {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct WorkspaceList {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Subcommand, Debug)]
pub enum WorkspaceCmd {
    #[command(name = "show", about = h("cli:help.workspace_show"))]
    Show(WorkspaceShow),
    #[command(name = "list", about = h("cli:help.workspace_list"))]
    List(WorkspaceList),
}

#[derive(Args, Debug)]
pub struct WorkspaceArgs {
    #[command(subcommand)]
    pub cmd: WorkspaceCmd,
}

#[derive(Args, Debug)]
pub struct ConfigExport {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_export_to"), long = "to")]
    pub to: Option<PathBuf>,
    #[arg(help = h("cli:help.option_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Subcommand, Debug)]
pub enum ConfigCmd {
    #[command(name = "export", about = h("cli:help.config_export"))]
    Export(ConfigExport),
}

#[derive(Args, Debug)]
pub struct ConfigArgs {
    #[command(subcommand)]
    pub cmd: ConfigCmd,
}

#[derive(Args, Debug)]
pub struct ConvList {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_conv_member"), long = "member")]
    pub member: Option<String>,
    #[arg(help = h("cli:help.option_conv_lead"), long = "lead")]
    pub lead: bool,
    #[arg(help = h("cli:help.option_conv_state"), long = "state")]
    pub state: Option<String>,
    #[arg(help = h("cli:help.option_since"), long = "since")]
    pub since: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct ConvNew {
    #[arg(help = h("cli:help.arg_conv_member"), value_name = "MEMBER")]
    pub member: Option<String>,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_conv_new_lead"), long = "lead")]
    pub lead: bool,
    #[arg(help = h("cli:help.option_related"), long = "related")]
    pub related: Option<String>,
    #[arg(help = h("cli:help.option_plan"), long = "plan")]
    pub plan: bool,
    #[arg(help = h("cli:help.option_preset"), long = "preset")]
    pub preset: Option<String>,
    #[arg(help = h("cli:help.option_with"), long = "with", value_name = "MEMBER", action = clap::ArgAction::Append)]
    pub with_members: Vec<String>,
    #[arg(help = h("cli:help.option_worktree"), long = "worktree", value_name = "SLUG")]
    pub worktree: Option<String>,
    #[arg(help = h("cli:help.option_worktree_yes"), long = "yes")]
    pub yes: bool,
    #[arg(help = h("cli:help.option_remote_control_launch"), long = "remote-control", overrides_with = "no_remote_control")]
    pub remote_control: bool,
    #[arg(long = "no-remote-control", overrides_with = "remote_control")]
    pub no_remote_control: bool,
    #[arg(help = h("cli:help.option_remote_control_name"), long = "remote-control-name", value_name = "NAME")]
    pub remote_control_name: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvResume {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_resume_yes"), long = "yes")]
    pub yes: bool,
    #[arg(help = h("cli:help.option_remote_control_launch"), long = "remote-control", overrides_with = "no_remote_control")]
    pub remote_control: bool,
    #[arg(long = "no-remote-control", overrides_with = "remote_control")]
    pub no_remote_control: bool,
    #[arg(help = h("cli:help.option_remote_control_name"), long = "remote-control-name", value_name = "NAME")]
    pub remote_control_name: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvBranch {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_remote_control_launch"), long = "remote-control", overrides_with = "no_remote_control")]
    pub remote_control: bool,
    #[arg(long = "no-remote-control", overrides_with = "remote_control")]
    pub no_remote_control: bool,
    #[arg(help = h("cli:help.option_remote_control_name"), long = "remote-control-name", value_name = "NAME")]
    pub remote_control_name: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvStop {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct ConvAttach {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvRename {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.arg_title"), value_name = "TITLE")]
    pub title: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvArchive {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvUnarchive {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct ConvClear {
    #[arg(help = h("cli:help.arg_conv"), value_name = "CONV")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct ConvSearch {
    #[arg(help = h("cli:help.arg_query"), value_name = "QUERY")]
    pub query: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_conv_member"), long = "member")]
    pub member: Option<String>,
    #[arg(help = h("cli:help.option_search_since"), long = "since")]
    pub since: Option<String>,
    #[arg(help = h("cli:help.option_search_until"), long = "until")]
    pub until: Option<String>,
    #[arg(help = h("cli:help.option_author"), long = "author")]
    pub author: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Subcommand, Debug)]
pub enum ConvCmd {
    #[command(name = "list", about = h("cli:help.conv_list"))]
    List(ConvList),
    #[command(name = "new", about = h("cli:help.conv_new"))]
    New(ConvNew),
    #[command(name = "resume", about = h("cli:help.conv_resume"))]
    Resume(ConvResume),
    #[command(name = "branch", about = h("cli:help.conv_branch"))]
    Branch(ConvBranch),
    #[command(name = "stop", about = h("cli:help.conv_stop"))]
    Stop(ConvStop),
    #[command(name = "attach", about = h("cli:help.conv_attach"))]
    Attach(ConvAttach),
    #[command(name = "rename", about = h("cli:help.conv_rename"))]
    Rename(ConvRename),
    #[command(name = "archive", about = h("cli:help.conv_archive"))]
    Archive(ConvArchive),
    #[command(name = "unarchive", about = h("cli:help.conv_unarchive"))]
    Unarchive(ConvUnarchive),
    #[command(name = "clear", about = h("cli:help.conv_clear"))]
    Clear(ConvClear),
    #[command(name = "search", about = h("cli:help.conv_search"))]
    Search(ConvSearch),
}

#[derive(Args, Debug)]
pub struct ConvArgs {
    #[command(subcommand)]
    pub cmd: ConvCmd,
}

#[derive(Args, Debug)]
pub struct TicketList {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_ticket_state"), long = "state", default_value = "open")]
    pub state: String,
    #[arg(help = h("cli:help.option_outcome_filter"), long = "outcome")]
    pub outcome: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct TicketShow {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct TicketNew {
    #[arg(help = h("cli:help.arg_member"), value_name = "MEMBER")]
    pub member: Option<String>,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_conv_lead"), long = "lead")]
    pub lead: bool,
    #[arg(help = h("cli:help.option_ticket_with"), long = "with", action = clap::ArgAction::Append)]
    pub with: Vec<String>,
    #[arg(help = h("cli:help.option_alongside"), long = "alongside")]
    pub alongside: bool,
}

#[derive(Args, Debug)]
pub struct TicketRemove {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.arg_member"), value_name = "MEMBER")]
    pub member: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_yes"), long = "yes", short = 'y')]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct TicketRename {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.arg_title"), value_name = "TITLE")]
    pub title: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketAdd {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.arg_member"), value_name = "MEMBER")]
    pub member: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_switch"), long = "switch")]
    pub switch: bool,
    #[arg(help = h("cli:help.option_alongside"), long = "alongside")]
    pub alongside: bool,
    #[arg(help = h("cli:help.option_yes"), long = "yes", short = 'y')]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct TicketRequestAgent {
    #[arg(help = h("cli:help.arg_member"), value_name = "MEMBER")]
    pub member: Option<String>,
    #[arg(help = h("cli:help.option_wait"), long = "wait", default_value = "100", value_parser = clap::value_parser!(i64).range(0..=110))]
    pub wait: i64,
    #[arg(help = h("cli:help.option_request"), long = "status")]
    pub status: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketRoster {
}

#[derive(Args, Debug)]
pub struct TicketSuggestClose {
    #[arg(help = h("cli:help.arg_outcome"), value_name = "OUTCOME")]
    pub outcome: String,
    #[arg(help = h("cli:help.option_outcome_by"), long = "by")]
    pub by: Option<String>,
    #[arg(help = h("cli:help.option_outcome_note"), long = "note")]
    pub note: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketRequests {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct TicketApprove {
    #[arg(help = h("cli:help.arg_request"), value_name = "REQUEST")]
    pub request: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_switch"), long = "switch")]
    pub switch: bool,
    #[arg(help = h("cli:help.option_alongside"), long = "alongside")]
    pub alongside: bool,
}

#[derive(Args, Debug)]
pub struct TicketDecline {
    #[arg(help = h("cli:help.arg_request"), value_name = "REQUEST")]
    pub request: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketSet {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_ticket_lead_may_add"), long = "lead-may-add-agents")]
    pub lead_may_add_agents: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketClose {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_yes"), long = "yes", short = 'y')]
    pub yes: bool,
    #[arg(help = h("cli:help.option_outcome"), long = "outcome")]
    pub outcome: Option<String>,
    #[arg(help = h("cli:help.option_outcome_by"), long = "by")]
    pub by: Option<String>,
    #[arg(help = h("cli:help.option_outcome_note"), long = "note")]
    pub note: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketOutcome {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.arg_outcome"), value_name = "OUTCOME")]
    pub outcome: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_outcome_by"), long = "by")]
    pub by: Option<String>,
    #[arg(help = h("cli:help.option_outcome_note"), long = "note")]
    pub note: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketReopen {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_ticket_resume"), long = "resume")]
    pub resume: bool,
}

#[derive(Args, Debug)]
pub struct TicketArchive {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketUnarchive {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct TicketClear {
    #[arg(help = h("cli:help.arg_ticket"), value_name = "REF")]
    pub ref_: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_yes"), long = "yes", short = 'y')]
    pub yes: bool,
}

#[derive(Subcommand, Debug)]
pub enum TicketCmd {
    #[command(name = "list", about = h("cli:help.ticket_list"))]
    List(TicketList),
    #[command(name = "show", about = h("cli:help.ticket_show"))]
    Show(TicketShow),
    #[command(name = "new", about = h("cli:help.ticket_new"))]
    New(TicketNew),
    #[command(name = "remove", about = h("cli:help.ticket_remove"))]
    Remove(TicketRemove),
    #[command(name = "rename", about = h("cli:help.ticket_rename"))]
    Rename(TicketRename),
    #[command(name = "add", about = h("cli:help.ticket_add"))]
    Add(TicketAdd),
    #[command(name = "request-agent", about = h("cli:help.ticket_request_agent"))]
    RequestAgent(TicketRequestAgent),
    #[command(name = "roster", about = h("cli:help.ticket_roster"))]
    Roster(TicketRoster),
    #[command(name = "suggest-close", about = h("cli:help.ticket_suggest_close"))]
    SuggestClose(TicketSuggestClose),
    #[command(name = "requests", about = h("cli:help.ticket_requests"))]
    Requests(TicketRequests),
    #[command(name = "approve", about = h("cli:help.ticket_approve"))]
    Approve(TicketApprove),
    #[command(name = "decline", about = h("cli:help.ticket_decline"))]
    Decline(TicketDecline),
    #[command(name = "set", about = h("cli:help.ticket_set"))]
    Set(TicketSet),
    #[command(name = "close", about = h("cli:help.ticket_close"))]
    Close(TicketClose),
    #[command(name = "outcome", about = h("cli:help.ticket_outcome"))]
    Outcome(TicketOutcome),
    #[command(name = "reopen", about = h("cli:help.ticket_reopen"))]
    Reopen(TicketReopen),
    #[command(name = "archive", about = h("cli:help.ticket_archive"))]
    Archive(TicketArchive),
    #[command(name = "unarchive", about = h("cli:help.ticket_unarchive"))]
    Unarchive(TicketUnarchive),
    #[command(name = "clear", about = h("cli:help.ticket_clear"))]
    Clear(TicketClear),
}

#[derive(Args, Debug)]
pub struct TicketArgs {
    #[command(subcommand)]
    pub cmd: TicketCmd,
}

#[derive(Args, Debug)]
pub struct ProjectList {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct ProjectSet {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_max_age_days"), long = "max-age-days")]
    pub max_age_days: Option<i64>,
    #[arg(help = h("cli:help.option_max_messages"), long = "max-messages")]
    pub max_messages: Option<i64>,
    #[arg(help = h("cli:help.option_board_start"), long = "board-start")]
    pub board_start: Option<String>,
    #[arg(help = h("cli:help.option_project_remote_control"), long = "remote-control")]
    pub remote_control: Option<String>,
    #[arg(help = h("cli:help.option_lead_remote_control"), long = "lead-remote-control")]
    pub lead_remote_control: Option<String>,
    #[arg(help = h("cli:help.option_ticket_prefix"), long = "ticket-prefix")]
    pub ticket_prefix: Option<String>,
    #[arg(help = h("cli:help.option_lead_may_add_agents"), long = "lead-may-add-agents")]
    pub lead_may_add_agents: Option<String>,
    #[arg(help = h("cli:help.option_folder_limit"), long = "folder-limit")]
    pub folder_limit: Option<i64>,
    #[arg(help = h("cli:help.option_auto_close_days"), long = "auto-close-days")]
    pub auto_close_days: Option<i64>,
    #[arg(help = h("cli:help.option_auto_close_off"), long = "auto-close-off")]
    pub auto_close_off: bool,
}

#[derive(Args, Debug)]
pub struct ProjectArchive {
    #[arg(help = h("cli:help.arg_project"), value_name = "NAME")]
    pub name: String,
}

#[derive(Args, Debug)]
pub struct ProjectRestore {
    #[arg(help = h("cli:help.arg_project"), value_name = "NAME")]
    pub name: String,
}

#[derive(Args, Debug)]
pub struct ProjectRm {
    #[arg(help = h("cli:help.arg_project"), value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_clear_records"), long = "clear-records")]
    pub clear_records: bool,
}

#[derive(Subcommand, Debug)]
pub enum ProjectCmd {
    #[command(name = "list", about = h("cli:help.project_list"))]
    List(ProjectList),
    #[command(name = "set", about = h("cli:help.project_set"))]
    Set(ProjectSet),
    #[command(name = "archive", about = h("cli:help.project_archive"))]
    Archive(ProjectArchive),
    #[command(name = "restore", about = h("cli:help.project_restore"))]
    Restore(ProjectRestore),
    #[command(name = "rm", about = h("cli:help.project_rm"))]
    Rm(ProjectRm),
}

#[derive(Args, Debug)]
pub struct ProjectArgs {
    #[command(subcommand)]
    pub cmd: ProjectCmd,
}

#[derive(Args, Debug)]
pub struct BriefShow {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct BriefEdit {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_brief_from"), long = "from", value_name = "FILE")]
    pub source: Option<String>,
}

#[derive(Args, Debug)]
pub struct BriefAddDoc {
    #[arg(help = h("cli:help.arg_brief_doc"), value_name = "PATH")]
    pub path: PathBuf,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
    #[arg(help = h("cli:help.option_brief_doc_name"), long = "name")]
    pub name: Option<String>,
}

#[derive(Args, Debug)]
pub struct BriefRmDoc {
    #[arg(help = h("cli:help.arg_brief_doc_name"), value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Subcommand, Debug)]
pub enum BriefCmd {
    #[command(name = "show", about = h("cli:help.brief_show"))]
    Show(BriefShow),
    #[command(name = "edit", about = h("cli:help.brief_edit"))]
    Edit(BriefEdit),
    #[command(name = "add-doc", about = h("cli:help.brief_add_doc"))]
    AddDoc(BriefAddDoc),
    #[command(name = "rm-doc", about = h("cli:help.brief_rm_doc"))]
    RmDoc(BriefRmDoc),
}

#[derive(Args, Debug)]
pub struct BriefArgs {
    #[command(subcommand)]
    pub cmd: BriefCmd,
}

#[derive(Args, Debug)]
pub struct SpaceList {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct SpaceAdd {
    #[arg(help = h("cli:help.arg_space"), value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.option_space_title"), long = "title")]
    pub title: Option<String>,
}

#[derive(Args, Debug)]
pub struct SpaceRename {
    #[arg(help = h("cli:help.arg_space"), value_name = "NAME")]
    pub name: String,
    #[arg(help = h("cli:help.arg_space_title"), value_name = "TITLE")]
    pub title: String,
}

#[derive(Args, Debug)]
pub struct SpaceRm {
    #[arg(help = h("cli:help.arg_space"), value_name = "NAME")]
    pub name: String,
}

#[derive(Args, Debug)]
pub struct SpaceMove {
    #[arg(help = h("cli:help.arg_project"), value_name = "PROJECT")]
    pub project: String,
    #[arg(help = h("cli:help.arg_space"), value_name = "SPACE")]
    pub space: Option<String>,
    #[arg(help = h("cli:help.option_space_none"), long = "none")]
    pub none: bool,
}

#[derive(Subcommand, Debug)]
pub enum SpaceCmd {
    #[command(name = "list", about = h("cli:help.space_list"))]
    List(SpaceList),
    #[command(name = "add", about = h("cli:help.space_add"))]
    Add(SpaceAdd),
    #[command(name = "rename", about = h("cli:help.space_rename"))]
    Rename(SpaceRename),
    #[command(name = "rm", about = h("cli:help.space_rm"))]
    Rm(SpaceRm),
    #[command(name = "move", about = h("cli:help.space_move"))]
    Move(SpaceMove),
}

#[derive(Args, Debug)]
pub struct SpaceArgs {
    #[command(subcommand)]
    pub cmd: SpaceCmd,
}

#[derive(Args, Debug)]
pub struct ConsoleLog {
    #[arg(help = h("cli:help.option_limit"), long = "limit", default_value = "50", value_parser = clap::value_parser!(i64).range(1..=1000))]
    pub limit: i64,
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Subcommand, Debug)]
pub enum ConsoleCmd {
    #[command(name = "log", about = h("cli:help.console_log"))]
    Log(ConsoleLog),
}

#[derive(Args, Debug)]
pub struct ConsoleArgs {
    #[arg(help = h("cli:help.option_console_project"), long = "project")]
    pub project: Option<String>,
    #[arg(long = "user-id", hide = true)]
    pub user_id: Option<String>,
    #[arg(long = "address", hide = true, default_value = "local")]
    pub address: String,
    #[command(subcommand)]
    pub cmd: Option<ConsoleCmd>,
}

#[derive(Args, Debug)]
pub struct FoldersAdd {
    #[arg(help = h("cli:help.arg_folder"), value_name = "PATH")]
    pub path: PathBuf,
}

#[derive(Args, Debug)]
pub struct FoldersRm {
    #[arg(help = h("cli:help.arg_folder"), value_name = "PATH")]
    pub path: PathBuf,
}

#[derive(Args, Debug)]
pub struct FoldersList {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Subcommand, Debug)]
pub enum FoldersCmd {
    #[command(name = "add", about = h("cli:help.folders_add"))]
    Add(FoldersAdd),
    #[command(name = "rm", about = h("cli:help.folders_rm"))]
    Rm(FoldersRm),
    #[command(name = "list", about = h("cli:help.folders_list"))]
    List(FoldersList),
}

#[derive(Args, Debug)]
pub struct FoldersArgs {
    #[command(subcommand)]
    pub cmd: FoldersCmd,
}

#[derive(Args, Debug)]
pub struct ServerShow {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct ServerListen {
    #[arg(help = h("cli:help.option_server_local"), long = "local")]
    pub local: bool,
    #[arg(help = h("cli:help.option_server_private"), long = "private")]
    pub private: bool,
    #[arg(help = h("cli:help.option_server_address"), long = "address", action = clap::ArgAction::Append)]
    pub address: Vec<String>,
    #[arg(help = h("cli:help.option_server_port"), long = "port")]
    pub port: Option<i64>,
}

#[derive(Args, Debug)]
pub struct ServerTrust {
    #[arg(help = h("cli:help.arg_server_address"), value_name = "ADDRESS")]
    pub address: String,
}

#[derive(Args, Debug)]
pub struct ServerUntrust {
    #[arg(help = h("cli:help.arg_server_address"), value_name = "ADDRESS")]
    pub address: String,
}

#[derive(Args, Debug)]
pub struct ServerBlock {
    #[arg(help = h("cli:help.arg_server_address"), value_name = "ADDRESS")]
    pub address: String,
}

#[derive(Args, Debug)]
pub struct ServerUnblock {
    #[arg(help = h("cli:help.arg_server_address"), value_name = "ADDRESS")]
    pub address: String,
}

#[derive(Args, Debug)]
pub struct ServerPublicUrl {
    #[arg(help = h("cli:help.arg_server_url"), value_name = "URL", default_value = "")]
    pub url: String,
    #[arg(help = h("cli:help.option_server_clear"), long = "clear")]
    pub clear: bool,
}

#[derive(Args, Debug)]
pub struct ServerRequireHttps {
    #[arg(value_name = "on|off")]
    pub value: String,
}

#[derive(Args, Debug)]
pub struct ServerLeadMayAddAgents {
    #[arg(value_name = "on|off")]
    pub value: String,
}

#[derive(Args, Debug)]
pub struct ServerAccess {
    #[arg(value_name = "any|proxy-only")]
    pub value: String,
}

#[derive(Args, Debug)]
pub struct ServerRestart {
}

#[derive(Args, Debug)]
pub struct ServerResetNetwork {
}

#[derive(Subcommand, Debug)]
pub enum ServerCmd {
    #[command(name = "show", about = h("cli:help.server_show"))]
    Show(ServerShow),
    #[command(name = "listen", about = h("cli:help.server_listen"))]
    Listen(ServerListen),
    #[command(name = "trust", about = h("cli:help.server_trust"))]
    Trust(ServerTrust),
    #[command(name = "untrust", about = h("cli:help.server_untrust"))]
    Untrust(ServerUntrust),
    #[command(name = "block", about = h("cli:help.server_block"))]
    Block(ServerBlock),
    #[command(name = "unblock", about = h("cli:help.server_unblock"))]
    Unblock(ServerUnblock),
    #[command(name = "public-url", about = h("cli:help.server_public_url"))]
    PublicUrl(ServerPublicUrl),
    #[command(name = "require-https", about = h("cli:help.server_require_https"))]
    RequireHttps(ServerRequireHttps),
    #[command(name = "lead-may-add-agents", about = h("cli:help.server_lead_may_add_agents"))]
    LeadMayAddAgents(ServerLeadMayAddAgents),
    #[command(name = "access", about = h("cli:help.server_access"))]
    Access(ServerAccess),
    #[command(name = "restart", about = h("cli:help.server_restart"))]
    Restart(ServerRestart),
    #[command(name = "reset-network", about = h("cli:help.server_reset_network"))]
    ResetNetwork(ServerResetNetwork),
}

#[derive(Args, Debug)]
pub struct ServerArgs {
    #[command(subcommand)]
    pub cmd: ServerCmd,
}

#[derive(Args, Debug)]
pub struct AutostartStatus {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Args, Debug)]
pub struct AutostartOn {
    #[arg(help = h("cli:help.option_autostart_yes"), long = "yes")]
    pub yes: bool,
}

#[derive(Args, Debug)]
pub struct AutostartOff {
}

#[derive(Args, Debug)]
pub struct AutostartAppOn {
}

#[derive(Args, Debug)]
pub struct AutostartAppOff {
}

#[derive(Subcommand, Debug)]
pub enum AutostartAppCmd {
    #[command(name = "on", about = h("cli:help.autostart_app_on"))]
    On(AutostartAppOn),
    #[command(name = "off", about = h("cli:help.autostart_app_off"))]
    Off(AutostartAppOff),
}

#[derive(Args, Debug)]
pub struct AutostartAppArgs {
    #[command(subcommand)]
    pub cmd: AutostartAppCmd,
}

#[derive(Subcommand, Debug)]
pub enum AutostartCmd {
    #[command(name = "status", about = h("cli:help.autostart_status"))]
    Status(AutostartStatus),
    #[command(name = "on", about = h("cli:help.autostart_on"))]
    On(AutostartOn),
    #[command(name = "off", about = h("cli:help.autostart_off"))]
    Off(AutostartOff),
    #[command(name = "app", about = h("cli:help.autostart_app"), arg_required_else_help = true)]
    App(AutostartAppArgs),
}

#[derive(Args, Debug)]
pub struct AutostartArgs {
    #[command(subcommand)]
    pub cmd: AutostartCmd,
}

#[derive(Args, Debug)]
pub struct LeadStart {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct LeadStop {
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Args, Debug)]
pub struct LeadFolder {
    #[arg(help = h("cli:help.arg_lead_folder"), value_name = "PATH")]
    pub path: Option<PathBuf>,
    #[arg(help = h("cli:help.option_lead_rubban"), long = "rubban")]
    pub rubban: bool,
    #[arg(help = h("cli:help.option_overlap_yes"), long = "yes")]
    pub yes: bool,
    #[arg(help = h("cli:help.option_workspace"), long = "workspace", short = 'w')]
    pub workspace: Option<String>,
}

#[derive(Subcommand, Debug)]
pub enum LeadCmd {
    #[command(name = "start", about = h("cli:help.lead_start"))]
    Start(LeadStart),
    #[command(name = "stop", about = h("cli:help.lead_stop"))]
    Stop(LeadStop),
    #[command(name = "folder", about = h("cli:help.lead_folder"))]
    Folder(LeadFolder),
}

#[derive(Args, Debug)]
pub struct LeadArgs {
    #[command(subcommand)]
    pub cmd: LeadCmd,
}

#[derive(Args, Debug)]
pub struct UserAdd {
    #[arg(value_name = "USERNAME")]
    pub username: String,
}

#[derive(Args, Debug)]
pub struct UserPasswd {
    #[arg(value_name = "USERNAME")]
    pub username: String,
}

#[derive(Args, Debug)]
pub struct UserRm {
    #[arg(value_name = "USERNAME")]
    pub username: String,
}

#[derive(Args, Debug)]
pub struct UserRevoke {
    #[arg(value_name = "USERNAME")]
    pub username: String,
}

#[derive(Args, Debug)]
pub struct UserList {
    #[arg(help = h("cli:help.option_json"), long = "json")]
    pub as_json: bool,
}

#[derive(Subcommand, Debug)]
pub enum UserCmd {
    #[command(name = "add", about = h("cli:help.user_add"))]
    Add(UserAdd),
    #[command(name = "passwd", about = h("cli:help.user_passwd"))]
    Passwd(UserPasswd),
    #[command(name = "rm", about = h("cli:help.user_rm"))]
    Rm(UserRm),
    #[command(name = "revoke", about = h("cli:help.user_revoke"))]
    Revoke(UserRevoke),
    #[command(name = "list", about = h("cli:help.user_list"))]
    List(UserList),
}

#[derive(Args, Debug)]
pub struct UserArgs {
    #[command(subcommand)]
    pub cmd: UserCmd,
}

#[derive(Subcommand, Debug)]
pub enum RubCmd {
    /// Hidden: the detached service process (Python `python -m rubban.service`).
    #[command(name = "rubban.service", hide = true)]
    ServiceEntry(ServiceEntry),
    #[command(name = "init", about = h("cli:help.init"))]
    Init(Init),
    #[command(name = "up", about = h("cli:help.up"))]
    Up(Up),
    #[command(name = "status", about = h("cli:help.status"))]
    Status(Status_),
    #[command(name = "attach", about = h("cli:help.attach"))]
    Attach(Attach),
    #[command(name = "down", about = h("cli:help.down"))]
    Down(Down),
    #[command(name = "serve", about = h("cli:help.serve"))]
    Serve(Serve),
    #[command(name = "doctor", about = h("cli:help.doctor"))]
    Doctor(Doctor),
    #[command(name = "purge-removed", about = h("cli:help.purge_removed"))]
    PurgeRemoved(PurgeRemoved),
    #[command(name = "reset", about = h("cli:help.reset"))]
    Reset(Reset),
    #[command(name = "member", about = h("cli:help.member"), arg_required_else_help = true)]
    Member(MemberArgs),
    #[command(name = "workspace", about = h("cli:help.workspace"), arg_required_else_help = true)]
    Workspace(WorkspaceArgs),
    #[command(name = "config", about = h("cli:help.config"), arg_required_else_help = true)]
    Config(ConfigArgs),
    #[command(name = "conv", about = h("cli:help.conv"), arg_required_else_help = true)]
    Conv(ConvArgs),
    #[command(name = "ticket", about = h("cli:help.ticket"), arg_required_else_help = true)]
    Ticket(TicketArgs),
    #[command(name = "project", about = h("cli:help.project"), arg_required_else_help = true)]
    Project(ProjectArgs),
    #[command(name = "brief", about = h("cli:help.brief"), arg_required_else_help = true)]
    Brief(BriefArgs),
    #[command(name = "space", about = h("cli:help.space"), arg_required_else_help = true)]
    Space(SpaceArgs),
    #[command(name = "console", about = h("cli:help.console"))]
    Console(ConsoleArgs),
    #[command(name = "folders", about = h("cli:help.folders"), arg_required_else_help = true)]
    Folders(FoldersArgs),
    #[command(name = "server", about = h("cli:help.server"), arg_required_else_help = true)]
    Server(ServerArgs),
    #[command(name = "autostart", about = h("cli:help.autostart"), arg_required_else_help = true)]
    Autostart(AutostartArgs),
    #[command(name = "lead", about = h("cli:help.lead"), arg_required_else_help = true)]
    Lead(LeadArgs),
    #[command(name = "user", about = h("cli:help.user"), arg_required_else_help = true)]
    User(UserArgs),
}

#[derive(Parser, Debug)]
#[command(name = "rub", about = h("cli:help.app"), arg_required_else_help = true, disable_version_flag = true)]
pub struct RubArgs {
    #[arg(help = h("cli:help.option_version"), long = "version")]
    pub version: bool,
    #[command(subcommand)]
    pub cmd: Option<RubCmd>,
}


#[derive(Args, Debug)]
pub struct ServiceEntry {
    #[arg(long = "workspace")]
    pub workspace: Option<String>,
}
