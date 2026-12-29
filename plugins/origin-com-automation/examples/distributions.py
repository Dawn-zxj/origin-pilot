"""Origin statistical and field examples with deterministic synthetic data."""

import argparse
import csv
from pathlib import Path
import numpy as np
from origin_com_automation.com.origin_api import OriginController
from origin_com_automation.tools.health import count_origin_processes


def checked(result):
    if not result.success:
        raise RuntimeError(result.to_dict())
    return result.data


def generate(folder: Path):
    if count_origin_processes():
        raise RuntimeError("Close Origin before running the examples")
    folder.mkdir(parents=True, exist_ok=False)
    rng = np.random.default_rng(530)
    origin = OriginController()

    def table(name, headers, columns):
        path = folder / f"{name}.csv"
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            writer.writerows(zip(*columns, strict=True))
        ws = checked(
            origin.import_data(
                file_path=str(path), worksheet_name=name, source_mode="snapshot", has_header=True
            )
        )["worksheet_ref"]
        checked(origin.execute_labtalk(script=f"win -a {name};"))
        return ws

    def plot(name, command, style):
        print(name, command)
        before = {item["name"] for item in checked(origin.list_objects())["graphs"]}
        checked(origin.execute_labtalk(script=command))
        created = [
            item["name"]
            for item in checked(origin.list_objects())["graphs"]
            if item["name"] not in before
        ]
        if len(created) != 1:
            raise RuntimeError(f"Expected one new graph for {name}, got {created}")
        graph = created[0]
        checked(origin.configure_graph(graph_name=graph, options={}, labtalk=style))
        r = origin.export_graph(
            graph_name=graph,
            output_path=str(folder / f"{name}.svg"),
            export_format="svg",
            repair_text_overlines=True,
        )
        checked(r)

    checked(origin.start(visible=False, attach=False))
    try:
        colors = ["#2D6DF6", "#21BF9D", "#FFB42C", "#F4517F"]
        axes = "layer.x.label.pt=24;layer.y.label.pt=24;layer.x.thickness=1.5;layer.y.thickness=1.5;XB.fsize=29;YL.fsize=29;"
        # Four groups with one additional observation per group.
        groups = [
            np.r_[rng.normal(mean, std, 79), out]
            for mean, std, out in [(21, 3, 37), (38, 6, 61), (32, 4, 13), (54, 7, 79)]
        ]
        ws = table("Batches", ["Index", "A", "B", "C", "D"], [range(80), *groups])
        plot(
            "Boxes",
            f"plotxy iy:={ws}!((1,2),(1,3),(1,4),(1,5)) plot:=206 ogl:=<new template:=box name:=Boxes>;",
            "layer -gu;"
            + axes
            + 'label -r legend;label -yl "Strength (MPa)";label -xb "Batch";'
            + "".join(f'set %({i},@D) -pfb color("{c}");' for i, c in enumerate(colors, 1)),
        )
        diameter = np.r_[rng.normal(48, 6, 640), rng.normal(78, 8, 360)]
        table("Particles", ["Index", "Diameter"], [range(1000), diameter])
        plot(
            "Distribution",
            "plotxy iy:=(1,2) plot:=219 ogl:=<new template:=hist name:=Distribution>;",
            axes
            + 'label -r legend;label -xb "Diameter (nm)";label -yl "Particle count";set %(1,@D) -pfb color("#FE6841");',
        )
        theta = np.arange(361)
        radius = 0.12 + 0.88 * np.cos(3 * np.deg2rad(theta - 12)) ** 2
        table("Angles", ["Angle", "Intensity"], [theta, radius])
        plot(
            "Angular",
            "plotxy iy:=(1,2) plot:=192 ogl:=<new template:=Polar name:=Angular>;",
            'label -r legend;label -yl "Intensity (a.u.)";set %(1,@D) -c color("#7F23E5");set %(1,@D) -w 3200;set %(1,@D) -k 0;set %(1,@D) -l 1;',
        )
        checked(
            origin.execute_labtalk(
                script="win -t mat;matrix -ps DIM 90 90;matrix -ps X -3 3;matrix -ps Y -3 3;matrix -v exp(-((x+1.1)^2+(y+0.8)^2))+0.8*exp(-((x-1.2)^2+(y-1)^2)/1.8);"
            )
        )
        plot(
            "Heat",
            "plotm im:=<active> plot:=105 ogl:=<new template:=Heat_Map name:=Heat>;",
            axes + 'label -xb "X (mm)";label -yl "Y (mm)";layer.cmap.palette$="Viridis.PAL";Spectrum1.title$="Intensity (a.u.)";',
        )
        checked(origin.save_project_copy(target_path=str(folder / "Distributions.opju")))
    finally:
        checked(origin.shutdown())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_directory", type=Path)
    generate(parser.parse_args().new_directory.resolve())
