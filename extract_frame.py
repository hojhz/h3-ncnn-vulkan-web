"""抽视频尾帧 → PNG。由 server.py 用 ComfyUI 的 .venv python 调用（系统 python 没 av）。
用法: python extract_frame.py <video> <out.png> [--first]
"""
import sys
import av


def main():
    if len(sys.argv) < 3:
        print("usage: extract_frame.py <video> <out.png> [--first]", file=sys.stderr)
        sys.exit(2)
    src, dst = sys.argv[1], sys.argv[2]
    want_first = "--first" in sys.argv[3:]
    with av.open(src) as c:
        stream = c.streams.video[0]
        target = None
        for frame in c.decode(stream):
            target = frame
            if want_first:
                break
        if target is None:
            raise RuntimeError("no frames decoded: " + src)
        target.to_image().save(dst)
    print(dst)


if __name__ == "__main__":
    main()
