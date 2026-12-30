import pytest

from cyber_worker.engine.shell_risk import removes, typed_part


@pytest.mark.parametrize("command", [
    "rm a.txt",
    "rm -rf ~/x",
    "/bin/rm a",
    "\\rm a",
    "sudo rm -rf /tmp/x",
    "sudo -u bob rm a",
    "cd x && rm a",
    "ls; rmdir b",
    "A=1 rm a",
    "ls | xargs rm",
    "find . -print0 | xargs -0 rm -f",
    "ls | xargs -I {} rm {}",
    "find . -name '*.log' -delete",
    "find . -exec rm {} \\;",
    "find . -exec sudo rm {} +",
    "bash -c 'rm -rf x'",
    'sh -c "sudo rm x"',
    "ssh host 'rm x'",
    'eval "rm x"',
    "for f in *; do rm $f; done",
    "if true; then rm a; fi",
    "echo $(rm a)",
    "(rm a)",
    "echo hi\nrm a",
    "git clean -fd",
    "git rm a.py",
    "rsync -a --delete a/ b/",
    "diskutil eraseDisk APFS x disk4",
    "mkfs.ext4 /dev/sdb",
    "mv a ~/.Trash/",
    "unlink a",
    "trash a",
    "python3 -c \"import shutil; shutil.rmtree('x')\"",
    "python3 -c 'import os; os.remove(\"x\")'",
    "Path('a').unlink()",
    "node -e 'fs.unlinkSync(\"a\")'",
])
def test_commands_that_delete(command):
    assert removes(command)


@pytest.mark.parametrize("command", [
    "ls -la",
    "cat rm.txt",
    "grep 'rm -rf' notes.txt",
    "grep -rn rm src",
    "man rm",
    "which rm",
    "echo rm",
    "npm run build",
    "alarm",
    "ls ~/rm",
    "cp a b",
    "mv a b",
    "mkdir -p x",
    "git status",
    "git clean -n",
    "git clean --dry-run",
    "git rm --cached a",
    "git log --grep=rm",
    "git commit -m 'rm old'",
    "find . -name '*.py' | wc -l",
    "find . -exec wc -l {} +",
    "docker ps",
    "python3 form.py",
    "sed -i '' '/^abc$/d' a.txt",
    "df -h",
    "rsync -a a/ b/",
    "diskutil list",
    "cat rm",
    "cd rm",
    "history | grep rm",
    "ls -la | sort",
    "chmod +x a.sh && ./a.sh",
    "terraform plan",
])
def test_commands_that_do_not(command):
    assert not removes(command)


def test_the_command_after_the_prompt():
    assert typed_part("me@mac ~ % rm a") == "rm a" and typed_part("root# ls") == "ls" and typed_part("ls") == "ls"
