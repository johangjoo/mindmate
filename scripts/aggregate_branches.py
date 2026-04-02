import subprocess

# Get the actual branch names from git
try:
    branches_output = subprocess.check_output(
        ["git", "branch"],
        text=True, encoding="utf-8"
    )
except UnicodeDecodeError:
    branches_output = subprocess.check_output(
        ["git", "branch"],
        text=True, encoding="cp949"
    )

branches = branches_output.replace("*", "").split()

output_file = "all_branches_content.txt"
script_file = "aggregate_branches.py"

with open(output_file, "w", encoding="utf-8") as out:
    for branch in branches:
        out.write(f"\n{'='*80}\n")
        out.write(f"BRANCH: {branch}\n")
        out.write(f"{'='*80}\n\n")
        
        # Get list of files in branch, handle Korean characters with quotepath=false
        try:
            files_raw = subprocess.check_output(
                ["git", "-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", branch],
                encoding="utf-8"
            ).splitlines()
            
            for file_path in files_raw:
                # Skip excluded files and common binary/hidden files
                if any(x in file_path for x in [".git/", ".pytest_cache/", "__pycache__/", "node_modules/", ".env"]):
                    continue
                if file_path == output_file or file_path == script_file:
                    continue
                
                out.write(f"\n--- FILE: {file_path} (Branch: {branch}) ---\n")
                try:
                    # git show expects path as it is, without quotes
                    content = subprocess.check_output(
                        ["git", "show", f"{branch}:{file_path}"],
                        encoding="utf-8", errors="replace"
                    )
                    out.write(content)
                    out.write("\n")
                except Exception as e:
                    out.write(f"[Could not read file {file_path}: {e}]\n")
        except Exception as e:
            out.write(f"[Could not list files for branch {branch}: {e}]\n")

print(f"Aggregation complete. Results saved to {output_file}")
