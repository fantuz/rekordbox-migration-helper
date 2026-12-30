"""Validate a manual/tag release and its tested artifacts before publication."""
import argparse
from hashlib import file_digest
import json
import os
import re
from pathlib import Path
import urllib.error
import urllib.request
from urllib.parse import quote

from release_tools import (
    MACOS_SIGNATURES_FILE, ROOT, changelog_notes, commit_history, full_commit_log,
    release_is_preview, release_notes, release_plan, verify_assets,
)


def github_reader(repo):
    def read(path):
        req=urllib.request.Request("https://api.github.com/repos/"+repo+"/"+path,
             headers={"Authorization":"Bearer "+os.environ["GH_TOKEN"],"Accept":"application/vnd.github+json",
                      "X-GitHub-Api-Version":"2022-11-28","User-Agent":"Library-Workbench-release"})
        with urllib.request.urlopen(req,timeout=25) as response:return json.load(response)
    return read


def validate_release_target(plan, ref, commit, read, default_branch="main"):
    """Return whether the reviewed commit already has the requested release tag."""
    tag=quote(plan["tag"],safe="")
    try:
        read("releases/tags/"+tag)
    except urllib.error.HTTPError as error:
        if error.code!=404:raise
    else:raise ValueError("This release already exists. Releases never overwrite existing assets.")
    try:
        target=read("git/ref/tags/"+tag)["object"]
    except urllib.error.HTTPError as error:
        if error.code!=404:raise
        if ref.startswith("refs/tags/"):raise ValueError("The triggering release tag no longer exists") from error
        return False
    seen=set()
    while target.get("type")=="tag":
        sha=target["sha"]
        if sha in seen or len(seen)>=8:raise ValueError("Invalid annotated release tag chain")
        seen.add(sha)
        target=read("git/tags/"+quote(sha,safe=""))["object"]
    if target.get("type")!="commit" or target.get("sha")!=commit:
        raise ValueError("Release tag no longer points at the checked commit")
    comparison=read("compare/"+quote(commit,safe="")+"..."+quote(default_branch,safe=""))
    if comparison.get("merge_base_commit",{}).get("sha")!=commit or comparison.get("status") not in ("ahead","identical"):
        raise ValueError("Release tags must point to a commit already merged into the default branch")
    return True


def validate_expected_source(expected, commit):
    """Reject a branch that moved between automatic validation and dispatch."""
    if expected and (not re.fullmatch(r'[0-9a-f]{40}', expected) or expected != commit):
        raise ValueError('The default branch moved after validation; the requested source commit does not match')


def main():
    parser=argparse.ArgumentParser()
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--assets",type=Path)
    mode.add_argument("--check-notes",action="store_true",help="Validate the changelog section matching VERSION")
    parser.add_argument("--installer-artifacts", type=Path, help="Directory containing validated installer artifacts")
    args=parser.parse_args()
    if args.installer_artifacts is not None and args.assets is None:
        parser.error("--installer-artifacts requires --assets")
    changelog=(ROOT/"CHANGELOG.md").read_text(encoding="utf-8")
    if args.check_notes:
        version=(ROOT/"VERSION").read_text(encoding="utf-8").strip()
        changelog_notes(version,changelog)
        print("Validated changelog section for",version)
        return
    validate_expected_source(os.environ.get("EXPECTED_SOURCE_COMMIT", ""), os.environ["GITHUB_SHA"])
    ref=os.environ["GITHUB_REF"]
    default_branch=os.environ.get("RELEASE_DEFAULT_BRANCH") or "main"
    plan=release_plan(os.environ.get("REQUESTED_RELEASE_VERSION",""),ref,default_branch)
    changelog_notes(plan["version"],changelog)
    tag_present = validate_release_target(plan,ref,os.environ["GITHUB_SHA"],github_reader(os.environ["GITHUB_REPOSITORY"]),default_branch)
    if args.assets:
        policy = os.environ.get("WORKBENCH_MACOS_DEVELOPER_ID", "")
        if policy not in ("", "false", "true"):
            raise ValueError("WORKBENCH_MACOS_DEVELOPER_ID must be true, false or unset")
        developer_id = policy == "true"
        names = verify_assets(args.assets, plan["version"], os.environ["GITHUB_SHA"], developer_id=developer_id)
        installers = ()
        if args.installer_artifacts is not None:
            from installer_artifacts import verify_and_collect
            installers = verify_and_collect(args.installer_artifacts, args.assets, plan["version"], os.environ["GITHUB_SHA"])
        from homebrew_cask import write_cask
        checksums = args.assets / "SHA256SUMS"
        cask = args.assets / "library-workbench.rb"
        write_cask(plan["version"], checksums, cask, developer_id=developer_id)
        with checksums.open("a", encoding="utf-8") as output:
            for metadata in (args.assets / MACOS_SIGNATURES_FILE, cask):
                with metadata.open("rb") as source:
                    digest = file_digest(source, "sha256").hexdigest()
                output.write(digest + "  " + metadata.name + "\n")
        history=commit_history(os.environ["GITHUB_SHA"])
        try:previous_tag=github_reader(os.environ["GITHUB_REPOSITORY"])("releases/latest")["tag_name"]
        except urllib.error.HTTPError as error:
            if error.code!=404:raise
            previous_tag=None
        notes=release_notes(plan["version"],os.environ["GITHUB_SHA"],changelog,history,previous_tag,
                            installer_downloads=installers, macos_release_metadata=True, developer_id=developer_id)
        (args.assets/"COMMIT-LOG.txt").write_text(full_commit_log(plan["version"],os.environ["GITHUB_SHA"],history),encoding="utf-8")
        (args.assets/"RELEASE-NOTES.md").write_text(notes,encoding="utf-8")
        if output_path := os.environ.get("GITHUB_OUTPUT"):
            with Path(output_path).open("a", encoding="utf-8") as output:
                output.write("tag_present=" + str(tag_present).lower() + "\n")
        print("Verified", len(names), "archives and", len(installers), "installers from the release commit")
    else:
        plan['prerelease']='true' if release_is_preview(plan['version'],os.environ.get('REQUESTED_PRERELEASE')=='true') else 'false'
        with Path(os.environ["GITHUB_OUTPUT"]).open("a",encoding="utf-8") as output:
            for key,value in plan.items():output.write(key+"="+value+"\n")
        print("Validated",plan["tag"],"from",ref)


if __name__=="__main__":main()
