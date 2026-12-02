import os
import sys

import matplotlib
import pandas as pd
import pytest

matplotlib.use("Agg")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

import pytae as pt
from pytae.plotting import Plotter


def test_plotter_constructs_default_axis():
    plotter = Plotter()
    assert "A" in plotter.axd
    assert plotter.fig is not None


def test_pie_plot_does_not_overwrite_plotter_df():
    df = pd.DataFrame({"cat": ["a", "b"], "val": [1, 2]})
    plotter = Plotter(df)
    plotter.plot(kind="pie", x="cat", y="val", by="cat")
    pd.testing.assert_frame_equal(plotter.df, df)


def test_unknown_mosaic_on_key_raises():
    df = pd.DataFrame({"cat": ["a", "b"], "val": [1, 2]})
    plotter = Plotter(df, mosaic="AB")
    with pytest.raises(ValueError, match="Unknown mosaic key"):
        plotter.plot(kind="bar", x="cat", y="val", on="Z")


def _facet_frame():
    return pd.DataFrame(
        {
            "species": ["Adelie"] * 3 + ["Gentoo"] * 3 + ["Chinstrap"] * 3 + ["Emperor"] * 3 + ["King"] * 3,
            "x": range(15),
            "y": [v * 2 for v in range(15)],
        }
    )


def test_facet_leaves_unfillable_grid_cells_blank():
    # 5 groups in a 2-column grid needs 3 rows (6 cells) -- the leftover cell must
    # stay blank, not become an empty/unused 6th axis.
    plotter = Plotter(_facet_frame()).facet(by="species", ncols=2, x="x", y="y", kind="line")
    assert len(plotter.axd) == 5
    assert len(plotter.fig.axes) == 5


def test_facet_one_axis_per_group_with_own_data():
    df = _facet_frame()
    plotter = Plotter(df).facet(by="species", ncols=2, x="x", y="y", kind="line")
    assert set(plotter.axd.keys()) == {"Adelie", "Gentoo", "Chinstrap", "Emperor", "King"}


def test_facet_sets_axis_titles_by_default():
    plotter = Plotter(_facet_frame()).facet(by="species", ncols=2, x="x", y="y", kind="line")
    assert plotter.axd["Adelie"].get_title() == "Adelie"


def test_facet_titles_can_be_disabled():
    plotter = Plotter(_facet_frame()).facet(by="species", ncols=2, x="x", y="y", kind="line", titles=False)
    assert plotter.axd["Adelie"].get_title() == ""


def test_facet_respects_categorical_order():
    df = _facet_frame()
    df["species"] = pd.Categorical(df["species"], categories=["King", "Emperor", "Gentoo", "Chinstrap", "Adelie"])
    plotter = Plotter(df).facet(by="species", x="x", y="y", kind="line")
    assert list(plotter.axd.keys()) == ["King", "Emperor", "Gentoo", "Chinstrap", "Adelie"]


def test_facet_default_ncols_is_roughly_square():
    plotter = Plotter(_facet_frame()).facet(by="species", x="x", y="y", kind="line")
    assert len(plotter.axd) == 5


def test_facet_no_groups_raises():
    df = _facet_frame()
    with pytest.raises(ValueError, match="no groups found"):
        Plotter(df[0:0]).facet(by="species", x="x", y="y", kind="line")


def test_facet_auto_layout_on_fig():
    plotter = Plotter(_facet_frame()).facet(by="species", ncols=2, x="x", y="y", kind="line")
    assert plotter.fig is not None
    assert len(plotter.axd) == 5


def test_facet_restores_full_df_not_just_last_group():
    df = _facet_frame()
    plotter = Plotter(df).facet(by="species", ncols=2, x="x", y="y", kind="line")
    pd.testing.assert_frame_equal(plotter.df, df)


def test_facet_rejects_ncols_less_than_one():
    with pytest.raises(ValueError, match="ncols must be at least 1"):
        Plotter(_facet_frame()).facet(by="species", ncols=0, x="x", y="y", kind="line")


def test_kde_column_without_by_works():
    df = pd.DataFrame({"a": [1.0, 2.0, 3.0, 4.0]})
    plotter = Plotter(df).plot(kind="kde", column="a")
    assert plotter.ax is not None


def test_scatter_missing_required_kwargs_raises():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    with pytest.raises(ValueError, match="kind='scatter' needs y="):
        Plotter(df).plot(kind="scatter", x="a")


def test_pie_missing_required_kwargs_raises():
    df = pd.DataFrame({"cat": ["a", "b"], "val": [1, 2]})
    with pytest.raises(ValueError, match="kind='pie' needs by="):
        Plotter(df).plot(kind="pie", y="val")


def test_hist_missing_required_kwarg_raises():
    df = pd.DataFrame({"a": [1, 2]})
    with pytest.raises(ValueError, match="kind='hist' needs column="):
        Plotter(df).plot(kind="hist")


def test_scatter_groups_by_category_with_labels():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4], "cat": ["x", "y"]})
    plotter = Plotter(df).plot(kind="scatter", x="a", y="b", by="cat")
    handles, labels = plotter.ax.get_legend_handles_labels()
    assert set(labels) == {"x", "y"}


def test_aggfunc_raises_helpful_error():
    df = pd.DataFrame({"a": [1, 2, 3]})
    with pytest.raises(ValueError, match="Plotter does not perform aggregation"):
        Plotter(df).plot(kind="hist", column="a", aggfunc="mean")


def test_supported_kwargs_lists_unsupported_and_controls():
    info = Plotter.supported_kwargs("scatter")
    assert set(info["unsupported"]) == {"dropna"}
    assert "on" in info["pytae_controls"]
    assert "palette" in info["pytae_controls"]


def test_supported_kwargs_kde_alias_matches_density():
    assert Plotter.supported_kwargs("kde") == Plotter.supported_kwargs("density")


def test_save_writes_figure(tmp_path):
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    out = tmp_path / "out.png"
    plotter = Plotter(df).plot(kind="scatter", x="a", y="b").save(str(out))
    assert out.exists()
    assert isinstance(plotter, Plotter)


def test_style_false_skips_spine_and_tick_cleanup():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    plotter = Plotter(df, mosaic="AB", style=False)
    plotter.plot(kind="scatter", x="a", y="b", on="A")
    _ = plotter.fig
    unused_ax = plotter.axd["B"]
    # style=False means the blank second axis keeps matplotlib's own default
    # ticks/spines instead of pytae hiding them.
    assert unused_ax.spines["bottom"].get_visible()


def test_style_true_hides_blank_axis_ticks():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    plotter = Plotter(df, mosaic="AB")
    plotter.plot(kind="scatter", x="a", y="b", on="A")
    _ = plotter.fig
    unused_ax = plotter.axd["B"]
    assert not unused_ax.has_data()
    assert unused_ax.xaxis.get_tick_params()["length"] == 0


def test_plotter_init_with_dataframe():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    p1 = Plotter(df)
    assert p1.df is df
    assert "A" in p1.axd

    p2 = Plotter(df, mosaic="AB")
    assert p2.df is df
    assert "B" in p2.axd


def test_df_pt_plotter_accessor():
    import pytae  # noqa: F401 registers df.pt

    df = pd.DataFrame({"x": ["a", "b", "c"], "y": [10, 20, 30]})
    p = df.pt.plot(kind="bar", x="x", y="y")
    assert isinstance(p, Plotter)
    assert p.ax is not None
    assert p.fig is not None


def test_box_plot_distribution_not_aggregated():
    df = pd.DataFrame(
        {
            "group": ["A", "A", "A", "B", "B", "B"],
            "val": [1, 2, 9, 10, 11, 20],
        }
    )
    p = Plotter(df).plot(kind="box", x="group", y="val")
    box_data = p.get_data("A")
    assert set(box_data.columns) == {"A", "B"}
    assert len(box_data["A"].dropna()) == 3
    assert len(box_data["B"].dropna()) == 3


def test_kde_hist_accepts_x_as_column_alias():
    df = pd.DataFrame({"val": [1.0, 2.0, 3.0, 4.0, 5.0]})
    # hist with x= instead of column=
    p_hist = Plotter(df).plot(kind="hist", x="val")
    assert p_hist.ax is not None

    # kde with x= instead of column=
    p_kde = Plotter(df).plot(kind="kde", x="val")
    assert p_kde.ax is not None


def test_palette_and_axis_labels():
    df = pd.DataFrame({"cat": ["x", "y"], "v1": [1, 2], "v2": [3, 4]})
    p = Plotter(df).plot(kind="bar", x="cat", y="v1", palette="tab10", xlabel="Category", ylabel="Value")
    assert p.ax.get_xlabel() == "Category"
    assert p.ax.get_ylabel() == "Value"


def test_heatmap_rendering():
    df = pd.DataFrame({"x": ["A", "A", "B", "B"], "y": ["C", "D", "C", "D"], "v": [1, 2, 3, 4]})
    p = Plotter(df).plot(kind="heatmap", x="x", y="v", by="y", annot=True)
    assert p.ax is not None
    table = p.get_data("A")
    assert table.shape == (2, 2)


def test_repr_png_returns_bytes():
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    p = Plotter(df).plot(kind="scatter", x="a", y="b")
    png_bytes = p._repr_png_()
    assert isinstance(png_bytes, bytes)
    assert png_bytes.startswith(b"\x89PNG")


def test_facet_sharex_sharey():
    df = pd.DataFrame({"group": ["g1", "g2"], "x": [1, 2], "y": [3, 4]})
    p = Plotter(df).facet(by="group", x="x", y="y", kind="line", sharex=True, sharey=True)
    assert len(p.axd) == 2


def test_pytae_dataframe_plotter_method():
    import pytae as pt

    df = pt.DataFrame({"day": ["Thur", "Fri"], "bill": [10, 20]})
    p = df.plot(x="day", y="bill", kind="bar")
    assert isinstance(p, Plotter)
    assert p.ax is not None
    assert not p.fig.axes[0].spines["top"].get_visible()


def test_plotter_nrows_ncols_without_mosaic():
    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    p = Plotter(df, nrows=1, ncols=2)
    assert set(p.axd.keys()) == {"A", "B"}
    p.plot(kind="scatter", on="A", x="x", y="y")
    p.plot(kind="line", on="B", x="x", y="y")
    _ = p.fig
    assert len(p.axd) == 2


def test_scatter_continuous_c_preserves_numeric_ticks():
    df = pd.DataFrame(
        {
            "x": list(range(50)),
            "y": list(range(50)),
            "val": [float(i * 1.5) for i in range(50)],
        }
    )
    p = Plotter(df).plot(kind="scatter", x="x", y="y", c="val", cmap="viridis")
    # Colorbar axis should have normal small number of ticks, not 50 category ticks
    cb_axes = [ax for ax in p.fig.axes if ax != p.axd["A"]]
    assert len(cb_axes) == 1
    assert len(cb_axes[0].get_yticks()) < 15


def test_plotter_pt_namespace_chaining():
    import pytae as pt

    df = pd.DataFrame({"day": ["Thur", "Fri"], "bill": [10, 20]})

    # Fluent .pt namespace throughout the entire pipeline
    p = df.pt.plot(kind="bar", x="day", y="bill").pt.set(ylabel="USD")
    assert isinstance(p, pt.Plotter)
    _ = p.fig
    assert not p.ax.spines["top"].get_visible()
    assert p.ax.get_ylabel() == "USD"


def test_control_kwargs_secondary_y_and_print_clip(capsys):
    import pytae as pt

    df = pd.DataFrame({"day": ["Thur", "Fri"], "bill": [10, 20], "tip": [2, 4]})

    # secondary_y=True should automatically route to A^
    p = (
        pt.Plotter(df, figsize=(8, 4))
        .plot(kind="bar", on="A", x="day", y="bill")
        .plot(kind="line", x="day", y="tip", secondary_y=True, print_data=True, clip_data=True)
    )
    _ = p.fig
    assert "A^" in p.axd
    captured = capsys.readouterr()
    assert "tip" in captured.out


def test_auto_facet_by_and_ncols():
    import pytae as pt

    df = pd.DataFrame(
        {
            "grp": ["g1", "g1", "g2", "g2", "g3", "g3"],
            "x": [1, 2, 1, 2, 1, 2],
            "y": [10, 20, 15, 25, 12, 22],
        }
    )

    # 1. Deferred df.pt.plotter with by and ncols auto-facets
    p1 = df.pt.plot(by="grp", ncols=3, style={"title": "Facet Title"}, kind="scatter", x="x", y="y")
    assert set(p1.axd.keys()) == {"g1", "g2", "g3"}
    assert p1.fig._suptitle.get_text() == "Facet Title"

    # 2. pytae DataFrame df.plotter with by and ncols auto-facets
    p2 = pt.DataFrame(df).plot(by="grp", ncols=3, kind="scatter", x="x", y="y")
    assert set(p2.axd.keys()) == {"g1", "g2", "g3"}

    # 3. Class constructor Plotter(df, by=..., ncols=...) auto-facets
    p3 = pt.Plotter(df, by="grp", ncols=3, kind="scatter", x="x", y="y")
    assert set(p3.axd.keys()) == {"g1", "g2", "g3"}

    # 4. col="grp" alias auto-facets
    p4 = pt.Plotter(df, col="grp", ncols=3).plot(kind="scatter", x="x", y="y")
    assert set(p4.axd.keys()) == {"g1", "g2", "g3"}

    # 5. Non-faceted subplots (no by) still creates standard panels A, B
    p5 = pt.Plotter(df, nrows=1, ncols=2)
    assert set(p5.axd.keys()) == {"A", "B"}


def test_plot_line_color_string_and_list():
    import matplotlib.colors as mcolors

    import pytae as pt

    df = pd.DataFrame({"day": ["Thur", "Fri", "Sat"], "bill": [10, 20, 30], "tip": [2, 4, 6]})

    # String color
    p = pt.Plotter(df).plot(kind="line", x="day", y="bill", color="crimson")
    _ = p.fig
    line_color = p.axd["A"].get_lines()[0].get_color()
    assert mcolors.to_hex(line_color) == mcolors.to_hex("crimson")

    # List of colors for multiple lines
    df_multi = pd.DataFrame({"day": ["Thur", "Fri"], "A": [1, 2], "B": [3, 4]})
    p2 = pt.Plotter(df_multi).plot(kind="line", x="day", y=["A", "B"], color=["crimson", "navy"])
    _ = p2.fig
    lines = p2.axd["A"].get_lines()
    assert mcolors.to_hex(lines[0].get_color()) == mcolors.to_hex("crimson")
    assert mcolors.to_hex(lines[1].get_color()) == mcolors.to_hex("navy")


def test_plot_scatter_by_title_labels_kwargs():
    import pytae as pt

    df = pd.DataFrame(
        {
            "species": ["Adelie", "Gentoo", "Adelie", "Gentoo"],
            "bill_len": [39.1, 46.5, 40.3, 48.0],
            "bill_dep": [18.7, 14.5, 18.0, 15.0],
            "size_col": [20, 40, 25, 45],
        }
    )

    p = pt.Plotter(df).plot(kind="scatter", x="bill_len",
        y="bill_dep",
        by="species",
        title="Penguin Bill Dimensions",
        s=df["size_col"],
        edgecolors="black",
    )
    _ = p.fig
    ax = p.axd["A"]
    assert ax.get_title() == "Penguin Bill Dimensions"
    assert ax.get_xlabel() == "bill_len"
    assert ax.get_ylabel() == "bill_dep"
    # Check collections have edgecolors set
    for coll in ax.collections:
        assert len(coll.get_edgecolors()) > 0


def test_heatmap_title_vmin_vmax_and_contrast():
    import pytae as pt

    df = pd.DataFrame(
        {
            "A": [1.0, 0.0, -1.0],
            "B": [0.0, 1.0, 0.5],
            "C": [-1.0, 0.5, 1.0],
        }
    )
    p = pt.Plotter(df).plot(kind="heatmap", annot=True,
        fmt=".2f",
        cmap="coolwarm",
        title="Correlation Heatmap",
        vmin=-1,
        vmax=1,
    )
    _ = p.fig
    ax = p.axd["A"]
    assert ax.get_title() == "Correlation Heatmap"
    images = ax.get_images()
    assert len(images) == 1
    assert images[0].get_clim() == (-1.0, 1.0)
    # Check text contrast: text annotations exist and contain black or white
    texts = ax.texts
    assert len(texts) == 9
    colors = {t.get_color() for t in texts}
    assert "white" in colors or "black" in colors


def test_unknown_palette_warning():
    import pytest

    import pytae as pt

    df = pd.DataFrame({"day": ["Thur", "Fri"], "bill": [10, 20]})
    with pytest.warns(UserWarning, match="Unknown palette 'non_existent_palette'"):
        _ = pt.Plotter(df).plot(kind="bar", x="day", y="bill", palette="non_existent_palette").fig


def test_facet_layout_kwargs_conflict_error():
    import pytest

    import pytae as pt

    df = pd.DataFrame({"grp": ["g1", "g2"], "x": [1, 2], "y": [3, 4]})

    with pytest.raises(ValueError, match="Cannot combine 'mosaic' with faceting"):
        pt.Plotter(df, mosaic="AB", ncols=2, by="grp", kind="line", x="x", y="y")

    with pytest.raises(ValueError, match="Cannot combine 'nrows' with faceting"):
        df.pt.plot(nrows=1, ncols=2, by="grp", kind="bar", x="x", y="y")

    with pytest.raises(ValueError, match="Cannot combine 'mosaic' with faceting"):
        pt.Plotter(df, "AB", by="grp", ncols=2, kind="scatter", x="x", y="y")

    with pytest.raises(ValueError, match="Cannot combine 'mosaic' with faceting"):
        pt.Plotter(df).facet(by="grp", ncols=2, mosaic="AB", kind="line", x="x", y="y")

    with pytest.raises(ValueError, match="Cannot combine 'nrows' with faceting"):
        pt.Plotter(df).facet(by="grp", ncols=2, nrows=1, kind="line", x="x", y="y")


def test_plotter_init_immediate_plot_and_unexpected_kwargs():
    import pytest

    import pytae as pt

    df = pd.DataFrame({"day": ["Thur", "Fri"], "bill": [10, 20]})

    # Passing plot kwargs to Plotter constructor draws immediately
    p = pt.Plotter(df, kind="bar", x="day", y="bill")
    assert p.axd["A"].has_data()

    # Unexpected kwargs raise TypeError
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        pt.Plotter(df, nonexistent_kwarg="invalid")


def test_box_palette_colors():
    import pytae as pt

    df = pd.DataFrame(
        {
            "species": ["Adelie", "Gentoo", "Adelie", "Gentoo"],
            "body_mass": [3000, 4500, 3200, 4700],
        }
    )
    p = pt.Plotter(df).plot(kind="box", x="species", y="body_mass", palette="Set1")
    _ = p.fig
    ax = p.axd["A"]
    assert len(ax.patches) == 2
    # Verify patches have facecolors assigned from palette
    c0 = ax.patches[0].get_facecolor()
    c1 = ax.patches[1].get_facecolor()
    assert c0 != c1


def test_plotter_layout_reapplies_rot_and_fontsize():
    df = pd.DataFrame({"day": ["Thursday", "Friday", "Saturday"], "bill": [10, 20, 30]})
    p = pt.Plotter(df).plot(kind="bar", x="day", y="bill", rot=45, fontsize=8)
    _ = p.fig
    ax = p.axd["A"]
    labels = ax.get_xticklabels()
    assert labels[0].get_rotation() == 45
    assert labels[0].get_fontsize() == 8


def test_plotter_manage_legend_respects_legend_false():
    df = pd.DataFrame({"day": ["Thur", "Fri"], "bill": [10, 20], "sex": ["M", "F"]})
    p = pt.Plotter(df).plot(kind="bar", x="day", y="bill", by="sex", legend=False)
    _ = p.fig
    ax = p.axd["A"]
    assert ax.get_legend() is None


def test_plotter_default_kind_layout_does_not_raise_keyerror():
    from pytae.plotting import create_plot

    df = pd.DataFrame({"a": [1, 2, 3], "b": [3, 1, 2]})
    p = create_plot(df, x="a", y="b")
    _ = p.fig
    assert p.axd["A"].has_data()

    df_facet = pd.DataFrame({"g": ["x", "y"], "x": [1, 2], "y": [3, 4]})
    pf = pt.Plotter(df_facet).facet(by="g", x="x", y="y")
    _ = pf.fig
    assert len(pf.axd) == 2


def test_plotter_numeric_x_dtype_preserved_for_line_and_area():
    df = pd.DataFrame({"x": [1, 2, 10], "y": [1, 4, 2]})
    p_line = pt.Plotter(df).plot(kind="line", x="x", y="y")
    data_line = p_line.get_data("A")
    assert pd.api.types.is_numeric_dtype(data_line["x"])

    p_area = pt.Plotter(df).plot(kind="area", x="x", y="y")
    data_area = p_area.get_data("A")
    assert pd.api.types.is_numeric_dtype(data_area["x"])


def test_plotter_line_style_and_width_handling():
    df = pd.DataFrame({"x": [1, 2], "A": [10, 20], "B": [30, 40]})
    # String style and int width
    p1 = pt.Plotter(df).plot(kind="line", x="x", y=["A", "B"], style="--", width=3)
    lines1 = p1.axd["A"].get_lines()
    for line_item in lines1:
        assert line_item.get_linestyle() == "--"
        assert line_item.get_linewidth() == 3

    # Dict style and dict width mapped by label
    p2 = pt.Plotter(df).plot(kind="line", x="x", y=["A", "B"], style={"B": ":", "A": "-."}, width={"B": 5, "A": 1})
    lines2 = p2.axd["A"].get_lines()
    for line_item in lines2:
        if line_item.get_label() == "A":
            assert line_item.get_linestyle() == "-."
            assert line_item.get_linewidth() == 1
        elif line_item.get_label() == "B":
            assert line_item.get_linestyle() == ":"
            assert line_item.get_linewidth() == 5


def test_plotter_grouped_scatter_xlim_ylim_rot_fontsize_s_col():
    df = pd.DataFrame(
        {
            "x": [1, 2, 3, 4],
            "y": [10, 20, 30, 40],
            "g": ["a", "a", "b", "b"],
            "sz": [15, 25, 35, 45],
        }
    )
    p = pt.Plotter(df).plot(kind="scatter", x="x", y="y", by="g", s="sz", xlim=(0, 10), ylim=(0, 50), rot=45, fontsize=9
    )
    ax = p.axd["A"]
    assert ax.get_xlim() == (0, 10)
    assert ax.get_ylim() == (0, 50)
    assert len(ax.collections) == 2


def test_plotter_color_string_and_box_color_list():
    df = pd.DataFrame(
        {
            "g": ["a", "b", "a", "b"],
            "v": [10, 20, 30, 40],
        }
    )
    # Grouped scatter with color="crimson" string
    p1 = pt.Plotter(df).plot(kind="scatter", x="v", y="v", by="g", color="crimson")
    assert len(p1.axd["A"].collections) == 2

    # Box plot with color list
    p2 = pt.Plotter(df).plot(kind="box", x="g", y="v", color=["crimson", "navy"])
    assert len(p2.axd["A"].patches) == 2


def test_plotter_heatmap_numpy_int_annotation_formatting():
    import numpy as np

    df = pd.DataFrame({"a": [np.int64(0), np.int64(100)], "b": [np.int64(100), np.int64(0)]})
    p = pt.Plotter(df).plot(kind="heatmap", annot=True, fmt=".2f", cmap="viridis")
    texts = [t.get_text() for t in p.axd["A"].texts]
    assert "100.00" in texts
    assert "0.00" in texts


def test_plotter_ungrouped_scatter_color_and_array_c():
    import numpy as np

    df = pd.DataFrame({"x": [1, 2, 3], "y": [4, 5, 6]})
    # c is string color name not in columns
    p1 = pt.Plotter(df).plot(kind="scatter", x="x", y="y", c="red")
    assert p1.axd["A"].has_data()

    # c is numpy array
    c_arr = np.array([0.1, 0.5, 0.9])
    p2 = pt.Plotter(df).plot(kind="scatter", x="x", y="y", c=c_arr)
    assert p2.axd["A"].has_data()


def test_plotter_pie_colors_list():
    df = pd.DataFrame({"cat": ["a", "b"], "val": [1, 2]})
    p = pt.Plotter(df).plot(kind="pie", by="cat", y="val", colors=["red", "blue"])
    assert p.axd["A"].has_data()


def test_plotter_list_y_order_and_aggregate_error():
    df = pd.DataFrame({"q": ["Q1", "Q2"], "rev": [100, 200], "cost": [40, 80]})
    p1 = pt.Plotter(df).plot(kind="bar", x="q", y=["rev", "cost"])
    assert list(p1.get_data("A").columns) == ["q", "rev", "cost"]

    # Passing aggregate raises ValueError
    with pytest.raises(ValueError, match="Plotter does not perform aggregation"):
        pt.Plotter(df).plot(kind="bar", x="q", y=["rev", "cost"], aggregate=True)


def test_plotter_hist_and_kde_with_by_on_duplicate_index():
    df = pd.DataFrame({"g": ["a", "a", "b", "b"], "v": [1.0, 2.0, 3.0, 4.0]}, index=[0, 0, 1, 1])
    # hist with duplicate index
    p_hist = pt.Plotter(df).plot(kind="hist", column="v", by="g")
    assert p_hist.axd["A"].has_data()

    # kde with duplicate index
    p_kde = pt.Plotter(df).plot(kind="kde", column="v", by="g")
    assert p_kde.axd["A"].has_data()


def test_plotter_layout_fontsize_both_axes_and_rot():
    # Plot Issue 1 (Review 2ec5bbba): fontsize applies to both axes, rot to category axis
    df = pd.DataFrame({"day": ["Thursday", "Friday", "Saturday"], "bill": [10, 20, 30]})
    p = pt.Plotter(df).plot(kind="bar", x="day", y="bill", rot=45, fontsize=8)
    _ = p.fig
    ax = p.axd["A"]
    yticks = ax.yaxis.get_major_ticks()
    if yticks:
        assert yticks[0].label1.get_size() == 8
    xticks = ax.xaxis.get_major_ticks()
    if xticks:
        assert xticks[0].label1.get_size() == 8
        assert xticks[0].label1.get_rotation() == 45


def test_plotter_line_style_width_integer_keys():
    # Plot Issue 2 (Review 2ec5bbba): style and width dicts with integer keys match stringified line labels
    df = pd.DataFrame({"x": [1, 2], 1: [10, 20], 2: [30, 40]})
    p = pt.Plotter(df).plot(kind="line", x="x", y=[1, 2], style={2: ":", 1: "-."}, width={2: 5, 1: 1})
    lines = p.axd["A"].get_lines()
    for line in lines:
        if line.get_label() == "1":
            assert line.get_linestyle() == "-."
            assert line.get_linewidth() == 1
        elif line.get_label() == "2":
            assert line.get_linestyle() == ":"
            assert line.get_linewidth() == 5


def test_plotter_hist_and_kde_with_by_having_missing_values():
    penguins = pt.sample("penguins")
    p_hist = pt.Plotter(penguins).plot(kind="hist", column="bill_length_mm", by="sex")
    assert p_hist.axd["A"].has_data()

    p_kde = pt.Plotter(penguins).plot(kind="kde", column="body_mass_g", by="sex")
    assert p_kde.axd["A"].has_data()


def test_plotter_pie_with_dropna():
    df = pd.DataFrame({"cat": ["a", "b", None], "val": [1, 2, 5]})
    p1 = pt.Plotter(df).plot(kind="pie", by="cat", y="val", dropna=False)
    assert p1.axd["A"].has_data()
    assert len(p1.get_data("A")) == 3
    p2 = pt.Plotter(df).plot(kind="pie", by="cat", y="val", dropna=True)
    assert p2.axd["A"].has_data()
    assert len(p2.get_data("A")) == 2


def test_plotter_style_dict_with_title_and_tight_layout():
    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    p = pt.Plotter(
        df,
        style={"title": "Custom Title", "tight_layout": True, "xlabel": "X Axis", "ylabel": "Y Axis"},
    ).plot(kind="scatter", x="x", y="y")
    _ = p.fig
    assert p.axd["A"].get_title() == "Custom Title"
    assert p.axd["A"].get_xlabel() == "X Axis"
    assert p.axd["A"].get_ylabel() == "Y Axis"


def test_plotter_heatmap_matrix_honors_annot_and_numeric():
    df = pd.DataFrame({"x": ["a", "b"], "c1": [1.0, 2.0], "c2": [3.0, 4.0]})
    p = pt.Plotter(df).plot(kind="heatmap", x="x", annot=True)
    assert p.axd["A"].has_data()
    assert p.get_data("A").shape == (2, 2)


def test_plotter_grouped_bar_by_value_equals_x_name():
    df = pd.DataFrame(
        {
            "year": [2020, 2020, 2021],
            "metric": ["year", "sales", "sales"],
            "value": [1, 10, 12],
        }
    )
    with pytest.raises(ValueError, match="collides with x-axis column name"):
        pt.Plotter(df).plot(kind="bar", x="year", y="value", by="metric")


def test_plotter_box_color_dict_with_integer_keys():
    df = pd.DataFrame({"g": [1, 1, 2, 2], "v": [1, 2, 3, 4]})
    p = pt.Plotter(df).plot(kind="box", x="g", y="v", color={1: "crimson", 2: "navy"})
    assert p.axd["A"].has_data()


def test_plotter_falsy_column_name_zero():
    # String column "0" works cleanly
    df_str = pd.DataFrame({"x": [1, 2], "y": [3, 4], "0": ["g1", "g2"]})
    p_bar_str = pt.Plotter(df_str).plot(kind="bar", x="x", y="y", by="0")
    assert p_bar_str.axd["A"].has_data()

    # Integer column 0 works cleanly
    df_int = pd.DataFrame({"x": [1, 2], "y": [3, 4], 0: ["g1", "g2"]})
    p_bar_int = pt.Plotter(df_int).plot(kind="bar", x="x", y="y", by=0)
    assert p_bar_int.axd["A"].has_data()


def test_plotter_invalid_style():
    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    with pytest.raises(ValueError, match="stylesheet 'non_existent_style_xyz' not recognized"):
        pt.Plotter(df, style="non_existent_style_xyz")

    with pytest.raises(ValueError, match="unknown style key 'bogus_key'"):
        pt.Plotter(df, style={"bogus_key": 123})


def test_plotter_normalized_by_category_collision_with_x():
    # Issue 4: stringified collision between by category and x column name
    df1 = pd.DataFrame({"1": ["a", "b", "c"], "g": [1, 1, 2], "v": [10, 20, 30]})
    with pytest.raises(ValueError, match="collides with x-axis column name"):
        pt.Plotter(df1).plot(kind="bar", x="1", y="v", by="g")

    df2 = pd.DataFrame({"nan": [1, 2, 3], "g": [None, None, "a"], "v": [10, 20, 30]})
    with pytest.raises(ValueError, match="collides with x-axis column name"):
        pt.Plotter(df2).plot(kind="bar", x="nan", y="v", by="g")


def test_plotter_integer_x_labels():
    # Issue 5: integer x column label is treated as column, not out-of-bounds positional index
    df = pd.DataFrame({1: ["a", "a", "b"], "g": ["x", "y", "x"], "v": [10, 20, 30]})
    p1 = pt.Plotter(df).plot(kind="bar", x=1, y="v", by="g")
    assert p1.axd["A"].has_data()

    df_2020 = pd.DataFrame({2020: ["a", "b", "c"], "v": [10, 20, 30]})
    p2 = pt.Plotter(df_2020).plot(kind="bar", x=2020, y="v")
    assert p2.axd["A"].has_data()


def test_plotter_integer_column_scatter_and_hexbin():
    # Issue 6: integer column label in scatter and hexbin
    df = pd.DataFrame({"x": [1, 2, 3], 0: [4, 5, 6], "g": ["a", "a", "b"]})
    p_scat = pt.Plotter(df).plot(kind="scatter", x="x", y=0)
    assert p_scat.axd["A"].has_data()

    p_hex = pt.Plotter(df).plot(kind="hexbin", x="x", y=0)
    assert p_hex.axd["A"].has_data()


def test_plotter_box_plot_with_cat_col_zero():
    # Issue 7: box grouping on column named 0
    df = pd.DataFrame({0: [1, 1, 2, 2], "v": [1.0, 2.0, 100.0, 200.0]})
    p_box_x = pt.Plotter(df).plot(kind="box", x=0, y="v")
    assert len(p_box_x.tables["A"].columns) == 2

    p_box_by = pt.Plotter(df).plot(kind="box", by=0, y="v")
    assert len(p_box_by.tables["A"].columns) == 2


def test_plotter_faceting_with_by_zero():
    # Issue 8: faceting on by=0
    df = pd.DataFrame({0: ["a", "a", "b", "b"], "x": [1, 2, 3, 4], "y": [10, 20, 30, 40]})
    p = pt.Plotter(df, by=0, ncols=2, kind="scatter", x="x", y="y")
    assert "a" in p.axd and "b" in p.axd
    assert p.axd["a"].has_data()
    assert p.axd["b"].has_data()

    p_acc = df.pt.plot(by=0, ncols=2, kind="scatter", x="x", y="y")
    assert "a" in p_acc.axd and "b" in p_acc.axd
    assert p_acc.axd["a"].has_data()
    assert p_acc.axd["b"].has_data()


def test_plotter_mixed_y_aggregate_true():
    # Issue 10: mixed integer and string column names in y with aggregate=True
    df = pd.DataFrame({"x": [1, 2], 0: [4, 5], "b": [7, 8]})
    p = pt.Plotter(df).plot(kind="bar", x="x", y=[0, "b"])
    assert p.axd["A"].has_data()


def test_plotter_kde_minimum_count_check():
    # Issue 11: kde raises ValueError when observation count per group < 2
    df = pd.DataFrame({"g": ["a", "b"], "v": [1.0, 2.0]})
    with pytest.raises(ValueError, match="kde/density plot requires at least two"):
        pt.Plotter(df).plot(kind="kde", column="v", by="g")


def test_plotter_sharex_and_sharey():
    df1 = pd.DataFrame({"x": [1, 2], "y": [10, 20]})
    df2 = pd.DataFrame({"x": [1, 2], "y": [100, 200]})
    p = pt.Plotter(mosaic="AB", sharey=True)
    p.plot(df1, kind="bar", on="A", x="x", y="y")
    p.plot(df2, kind="bar", on="B", x="x", y="y")
    _ = p.fig
    ax_a = p.axd["A"]
    ax_b = p.axd["B"]
    assert ax_a.get_shared_y_axes().joined(ax_a, ax_b)


def test_plotter_integer_coords_on_integer_columns():
    # Issue 5: integer coordinates x and y on DataFrame with integer column index
    df = pd.DataFrame([[10, 20], [30, 40]], columns=[1, 2])
    p1 = pt.Plotter(df).plot(kind="scatter", x=1, y=2)
    assert p1.axd["A"].has_data()

    p2 = pt.Plotter(df).plot(kind="line", x=1, y=2)
    assert p2.axd["A"].has_data()

    p3 = pt.Plotter(df).plot(kind="bar", x=1, y=2)
    assert p3.axd["A"].has_data()


def test_plotter_dropna_in_line_bar_heatmap():
    # Issue 6: dropna dropped NA values before reshaping/plotting
    df = pd.DataFrame(
        {
            "x": ["a", "b", None, "c"],
            "g": ["g1", "g1", "g2", "g2"],
            "y": [1.0, 2.0, 3.0, 4.0],
        }
    )
    # Line with dropna=True drops None row in x
    p_line = pt.Plotter(df).plot(kind="line", x="x", y="y", by="g", dropna=True)
    table_line = p_line.get_data("A")
    assert None not in table_line["x"].values

    # Bar with dropna=True
    p_bar = pt.Plotter(df).plot(kind="bar", x="x", y="y", by="g", dropna=True)
    table_bar = p_bar.get_data("A")
    assert None not in table_bar["x"].values

    # Heatmap with dropna=True
    p_heat = pt.Plotter(df).plot(kind="heatmap", x="x", y="y", by="g", dropna=True)
    table_heat = p_heat.get_data("A")
    assert None not in table_heat.index


def test_plotter_grouped_kde_singleton_raises_value_error():
    # Issue 7: Grouped kde requires at least 2 non-null observations in each group
    df = pd.DataFrame(
        {
            "g": ["A", "A", "B"],  # B has only 1 observation
            "v": [10.0, 20.0, 30.0],
        }
    )
    with pytest.raises(ValueError, match="at least two non-null observations in each group.*'B'"):
        pt.Plotter(df).plot(kind="kde", column="v", by="g")


def test_plotter_sharex_and_sharey_three_axes():
    df = pd.DataFrame({"x": [1, 2], "y": [10, 20]})
    p = pt.Plotter(mosaic="ABC", sharex=True, sharey=True)
    p.plot(df, kind="line", on="A", x="x", y="y")
    p.plot(df, kind="line", on="B", x="x", y="y")
    p.plot(df, kind="line", on="C", x="x", y="y")
    _ = p.fig
    ax_a = p.axd["A"]
    ax_b = p.axd["B"]
    ax_c = p.axd["C"]
    assert ax_a.get_shared_x_axes().joined(ax_a, ax_b)
    assert ax_a.get_shared_x_axes().joined(ax_a, ax_c)
    assert ax_a.get_shared_y_axes().joined(ax_a, ax_b)
    assert ax_a.get_shared_y_axes().joined(ax_a, ax_c)


def test_plotter_show_method():
    # Issue 10: Plotter.show() exists and is chainable
    df = pd.DataFrame({"x": [1, 2], "y": [10, 20]})
    p = pt.Plotter(df).plot(kind="line", x="x", y="y")
    ret = p.show()
    assert ret is p


def test_plotter_by_column_validation():
    # Issue 12: Validate that 'by' column exists in DataFrame
    df = pd.DataFrame({"x": [1, 2], "y": [10, 20]})
    with pytest.raises(KeyError, match="column 'nonexistent' for 'by' not found"):
        pt.Plotter(df).plot(kind="line", x="x", y="y", by="nonexistent")

    with pytest.raises(KeyError, match="column 'nonexistent' for 'by' not found"):
        pt.Plotter(df).plot(kind="bar", x="x", y="y", by="nonexistent")

    with pytest.raises(KeyError, match="column 'nonexistent' for 'by' not found"):
        pt.Plotter(df).plot(kind="scatter", x="x", y="y", by="nonexistent")

    with pytest.raises(KeyError, match="column 'nonexistent' for 'by' not found"):
        pt.Plotter(df).plot(kind="kde", column="y", by="nonexistent")

    with pytest.raises(KeyError, match="column 'nonexistent' for 'by' not found"):
        pt.Plotter(df).plot(kind="hist", column="y", by="nonexistent")


def test_plotter_hist_and_kde_no_dropna_warning():
    # Issue 13: dropna is supported in hist and kde without warning
    import warnings

    df = pd.DataFrame({"g": ["a", "a", None], "v": [1.0, 2.0, 3.0]})
    with warnings.catch_warnings(record=True) as record:
        warnings.simplefilter("always")
        pt.Plotter(df).plot(kind="hist", column="v", by="g", dropna=True)
    dropna_warnings = [w for w in record if "dropna" in str(w.message).lower()]
    assert len(dropna_warnings) == 0


def test_plotter_wide_data_optional_y():
    # When plotting wide data (e.g. from pivot), y is optional
    df = pd.DataFrame(
        {
            "day": ["Thur", "Fri"],
            "Lunch": [10.0, 15.0],
            "Dinner": [20.0, 25.0],
        }
    )
    p_barh = df.pt.plot(kind="barh", x="day")
    assert p_barh.axd["A"].has_data()

    p_line = df.pt.plot(kind="line", x="day")
    assert p_line.axd["A"].has_data()


def test_plotter_remap_coord_pandas2_and_3():
    from unittest.mock import MagicMock

    from pytae.plotting import _remap_coord_if_needed

    # Simulating pandas 2.x Index with _holds_integer() -> True
    mock_cols_pd2 = MagicMock()
    mock_cols_pd2.dtype.kind = "O"
    mock_cols_pd2._holds_integer.return_value = True
    mock_cols_pd2.__contains__.side_effect = lambda k: k in ["x", 0, "g"]
    assert _remap_coord_if_needed(mock_cols_pd2, 0) == 0
    assert _remap_coord_if_needed(mock_cols_pd2, "x") == "x"

    # Simulating pandas 3.x where Index does not have _holds_integer
    mock_cols_pd3 = MagicMock(spec=["dtype", "get_loc", "__contains__"])
    mock_cols_pd3.dtype.kind = "O"
    mock_cols_pd3.__contains__.side_effect = lambda k: k in ["x", 0, "g"]
    mock_cols_pd3.get_loc.side_effect = lambda k: ["x", 0, "g"].index(k)
    assert _remap_coord_if_needed(mock_cols_pd3, 0) == 1
    assert _remap_coord_if_needed(mock_cols_pd3, "x") == "x"



def test_style_scoped_rcparams_no_global_mutation():
    import matplotlib.pyplot as plt

    orig_bg = plt.rcParams["axes.facecolor"]
    orig_grid = plt.rcParams["axes.grid"]
    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})

    p1 = pt.Plotter(df, style="dark_background").plot(kind="line", x="x", y="y")
    _ = p1.fig
    assert plt.rcParams["axes.facecolor"] == orig_bg

    p2 = pt.Plotter(df, style={"axes.grid": True, "font.size": 13, "title": "Scoped"}).plot(kind="line", x="x", y="y")
    _ = p2.fig
    assert plt.rcParams["axes.grid"] == orig_grid
    assert p2.axd["A"].get_title() == "Scoped"
    p1.close()
    p2.close()


def test_configure_chaining_selectors_and_formatters():
    df_bar = pd.DataFrame({"q": ["Q1", "Q2"], "val": [1_500_000, -500_000]})
    df_line = pd.DataFrame({"q": ["Q1", "Q2"], "ratio": [12.5, 14.0]})

    p = pt.Plotter(
        mosaic="AB",
        style={"consolidate_legends": "panel", "title": "Dashboard", "title_kws": {"fontsize": 14}},
    )
    p.plot(df_bar, kind="bar", on="A", x="q", y="val")
    p.plot(df_line, kind="line", on="A^", x="q", y="ratio", color="red")
    p.plot(df_bar, kind="bar", on="B", x="q", y="val")

    (
        p.plot(kind="hline", y=0, on="primary", color="black", linestyle="--", linewidth=0.5)
        .plot(kind="vline", x=0, on="A", color="grey")
        .set(on="all", xlabel="", xrot=45, xha="right", fontsize=9)
        .set(on="primary", exclude="B", ylim=(-1_000_000, 2_000_000), yfmt="compact")
        .set(on="secondary", ylim=(0, 20), yfmt="%")
        .set(title={"A": "Panel A", "B": "Panel B"})
    )

    fig = p.fig
    assert fig._suptitle.get_text() == "Dashboard"
    assert p.axd["A"].get_title() == "Panel A"
    assert p.axd["B"].get_title() == "Panel B"
    assert p.axd["A"].get_ylim() == (-1_000_000.0, 2_000_000.0)
    assert p.axd["A^"].get_ylim() == (0.0, 20.0)
    # Panel-level consolidated legend merges A and A^ onto A and removes A^ legend
    assert p.axd["A"].get_legend() is not None
    leg_labels = [t.get_text() for t in p.axd["A"].get_legend().get_texts()]
    assert "val" in leg_labels and "ratio" in leg_labels
    assert p.axd["A^"].get_legend() is None
    # Formatters work cleanly
    assert p.axd["A"].yaxis.get_major_formatter()(1_500_000, 0) == "1.5M"
    assert p.axd["A^"].yaxis.get_major_formatter()(12.5, 0) == "12.5%"
    # Explicit xrot=45 from .set() is NOT overwritten by default bar rot=90
    assert p.axd["A"].get_xticklabels()[0].get_rotation() == 45

    # Calling .set() AFTER accessing .fig still works and doesn't duplicate legends
    p.set(on="B", ylim=(-2_000_000, 2_000_000))
    _ = p.fig
    assert p.axd["B"].get_ylim() == (-2_000_000.0, 2_000_000.0)
    p.close()


def test_apply_one_and_two_arg_helpers():
    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    p = pt.Plotter(df, mosaic="AB").plot(kind="line", on="A", x="x", y="y").plot(kind="line", on="B", x="x", y="y")

    seen_keys = []
    p.apply(lambda ax: ax.set_ylabel("val"), on="primary")
    p.apply(lambda k, ax: seen_keys.append(k), on="primary", exclude="B")
    _ = p.fig
    assert p.axd["A"].get_ylabel() == "val"
    assert p.axd["B"].get_ylabel() == "val"
    assert seen_keys == ["A"]


def test_no_per_panel_kwarg_bleed():
    df = pd.DataFrame({"x": [1, 2], "a": [10, 20], "b": [1, 2]})
    p = (
        pt.Plotter(df, mosaic="AB")
        .plot(kind="line", on="A", x="x", y="a", title="Only A", secondary_y=True)
        .plot(kind="line", on="B", x="x", y="b")
    )
    _ = p.fig
    assert "A^" in p.axd
    assert "B^" not in p.axd
    assert p.axd["B"].get_title() == ""


def test_unsupported_kind_raises_clear_error():
    from pytae.plotting import create_plot

    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    with pytest.raises(ValueError, match="unsupported kind 'corr'"):
        create_plot(df, kind="corr", x="x", y="y")
    with pytest.raises(ValueError, match="unsupported kind 'corr'"):
        pt.Plotter(df, kind="corr", x="x", y="y")


def test_plotter_stateless_no_data_or_named_geoms():
    assert hasattr(Plotter, "plot")
    assert hasattr(pt, "plot")
    assert hasattr(pt.DataFrame, "plot")
    assert not hasattr(Plotter, "data")
    assert not hasattr(Plotter, "bar")
    assert not hasattr(Plotter, "line")
    assert not hasattr(Plotter, "scatter")
    assert not hasattr(Plotter, "ribbon")
    assert not hasattr(Plotter, "hline")
    assert not hasattr(Plotter, "vline")
    assert not hasattr(Plotter, "hspan")
    assert not hasattr(Plotter, "vspan")


def test_heatmap_colorbar_toggle_and_flush_spines():
    df = pd.DataFrame({"a": [1.0, 2.0], "b": [3.0, 4.0]})
    p = pt.Plotter(df).plot(kind="heatmap", colorbar=False)
    assert len(p.fig.axes) == 1
    # Heatmap spines should NOT be pushed outward
    assert p.axd["A"].spines["bottom"].get_position() != ("outward", 5)


def test_facet_auto_figsize_and_save(tmp_path):
    df = pd.DataFrame({"g": ["a", "a", "b", "b", "c", "c", "d", "d"], "x": [1, 2] * 4, "y": [3, 4] * 4})
    out = tmp_path / "facet.png"
    p = df.pt.plot(by="g", ncols=2, kind="line", x="x", y="y").save(str(out))
    assert out.exists()
    w, h = p.fig.get_size_inches()
    assert w >= 8.0 and h >= 6.0


def test_consolidate_legends_figure_idempotent():
    df = pd.DataFrame({"x": [1, 2], "a": [10, 20], "b": [30, 40]})
    p = (
        pt.Plotter(df, mosaic="AB", style={"consolidate_legends": True})
        .plot(kind="line", on="A", x="x", y="a")
        .plot(kind="line", on="B", x="x", y="b")
    )
    fig1 = p.fig
    assert len(fig1.legends) == 1
    p.set(on="A", ylim=(0, 50))
    fig2 = p.fig
    assert len(fig2.legends) == 1


def test_configure_data_labels_bar_scatter_line():
    df_bar = pd.DataFrame({"cat": ["X", "Y"], "val": [12.34, 45.67]})
    df_scat = pd.DataFrame({"cat": ["X", "Y"], "rate": [3.5, float("nan")]})
    df_line = pd.DataFrame({"x": [1, 2], "y": [10.0, 20.0]})

    p = (
        pt.Plotter(mosaic="AB")
        .plot(df_bar, kind="bar", on="A", x="cat", y="val")
        .plot(df_scat, kind="scatter", on="A^", x="cat", y="rate", color="black")
        .plot(df_line, kind="line", on="B", x="x", y="y")
        .plot(kind="hline", y=15.0, on="B", color="grey")
        .set(on="A", data_labels=".1f", data_labels_kws={"fontsize": 8, "padding": 3})
        .set(on="A^", data_labels=".1f%", data_labels_kws={"xytext": (0, -12), "color": "black"})
        .set(on="B", data_labels="compact")
    )
    _ = p.fig

    bar_texts = [t.get_text() for t in p.axd["A"].texts]
    assert "12.3" in bar_texts and "45.7" in bar_texts

    # Scatter skips NaN and formats finite value with %
    scat_texts = [t.get_text() for t in p.axd["A^"].texts]
    assert scat_texts == ["3.5%"]

    # Line annotates its 2 data points and skips the hline reference line
    line_texts = [t.get_text() for t in p.axd["B"].texts]
    assert line_texts == ["10", "20"]


def test_configure_margins_partial_and_symmetric_limits():
    df_pos = pd.DataFrame({"x": [1, 2, 3], "y": [10.0, 20.0, 30.0]})
    df_mix = pd.DataFrame({"x": [1, 2, 3], "y": [-10.0, 5.0, 40.0]})

    p = (
        pt.Plotter(mosaic="AB")
        .plot(df_pos, kind="line", on="A", x="x", y="y")
        .plot(df_mix, kind="bar", on="B", x="x", y="y")
        .set(on="A", ymargin=0.2, ylim=(0, None))
        .set(on="B", ylim="symmetric")
    )
    _ = p.fig
    lo_a, hi_a = p.axd["A"].get_ylim()
    assert lo_a == 0.0
    assert hi_a > 30.0

    lo_b, hi_b = p.axd["B"].get_ylim()
    assert lo_b == pytest.approx(-hi_b)
    assert hi_b >= 40.0


def test_configure_xtick_every_and_xtick_fn():
    df = pd.DataFrame({"q": [f"2023-Q{i}" for i in range(1, 5)] + [f"2024-Q{i}" for i in range(1, 5)], "v": range(8)})
    p1 = pt.Plotter(df).plot(kind="bar", x="q", y="v").set(xtick_every=2, xrot=0)
    _ = p1.fig
    lbls1 = [t.get_text() for t in p1.axd["A"].get_xticklabels()]
    assert lbls1 == ["2023-Q1", "", "2023-Q3", "", "2024-Q1", "", "2024-Q3", ""]

    p2 = pt.Plotter(df).plot(kind="bar", x="q", y="v").set(xtick_fn=lambda s: s if "Q4" in s else "")
    _ = p2.fig
    lbls2 = [t.get_text() for t in p2.axd["A"].get_xticklabels()]
    assert lbls2 == ["", "", "", "2023-Q4", "", "", "", "2024-Q4"]

    with pytest.raises(ValueError, match="xtick_every must be a positive int"):
        pt.Plotter(df).plot(kind="bar", x="q", y="v").set(xtick_every=0)


def test_configure_abs_formatters():
    df = pd.DataFrame({"x": ["a", "b"], "v": [-1_500_000.0, 2_000_000.0]})
    p = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="abs_compact")
    _ = p.fig
    fmt = p.axd["A"].yaxis.get_major_formatter()
    assert fmt(-1_500_000.0, 0) == "1.5M"
    assert fmt(2_000_000.0, 0) == "2M"

    p2 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="$abs_compact")
    _ = p2.fig
    assert p2.axd["A"].yaxis.get_major_formatter()(-500_000.0, 0) == "$500K"

    p3 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="abs")
    _ = p3.fig
    assert p3.axd["A"].yaxis.get_major_formatter()(-42.0, 0) == "42"


def test_bar_per_category_color_dict():
    import matplotlib.colors as mcolors

    df = pd.DataFrame({"point": ["actual", "minimum", "ending"], "val": [12.0, 8.0, 10.5]})
    cmap = {"actual": "grey", "minimum": "red", "ending": "green"}
    p = pt.Plotter(df).plot(kind="bar", x="point", y="val", color=cmap)
    _ = p.fig
    patches = p.axd["A"].patches
    assert len(patches) == 3
    assert mcolors.to_hex(patches[0].get_facecolor()) == mcolors.to_hex("grey")
    assert mcolors.to_hex(patches[1].get_facecolor()) == mcolors.to_hex("red")
    assert mcolors.to_hex(patches[2].get_facecolor()) == mcolors.to_hex("green")


def test_hspan_and_vspan():
    df = pd.DataFrame({"x": [1, 2, 3, 4], "y": [10, 20, 30, 40]})
    p = (
        pt.Plotter(df, mosaic="AB")
        .plot(kind="line", on="A", x="x", y="y")
        .plot(kind="line", on="B", x="x", y="y")
        .plot(kind="hspan", ymin=15, ymax=25, on="primary", color="green", alpha=0.1)
        .plot(kind="vspan", xmin=2, xmax=3, on="A", color="blue", alpha=0.15)
    )
    _ = p.fig
    # Panel A got both hspan and vspan patches; panel B got only hspan
    assert len(p.axd["A"].patches) == 2
    assert len(p.axd["B"].patches) == 1


def test_configure_deprecated_alias():
    df = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    p = pt.Plotter(df).plot(kind="line", x="x", y="y")
    with pytest.warns(DeprecationWarning, match=r"Plotter\.configure\(\) is deprecated"):
        p.configure(ylabel="Deprecated")
    _ = p.fig
    assert p.axd["A"].get_ylabel() == "Deprecated"


def test_unified_pythonic_formatters_compact_axis_and_units():
    df = pd.DataFrame({"x": ["a", "b"], "v": [500_000.0, 2_000_000.0]})

    # 1. Per-value compact vs compact precision
    p1 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="compact:.2f")
    _ = p1.fig
    f1 = p1.axd["A"].yaxis.get_major_formatter()
    assert f1(1_250_000.0, 0) == "1.25M"
    assert f1(500_000.0, 0) == "500.00K"

    # 2. Axis-uniform compact (500K shown as 0.5M on a 0..2M axis)
    p2 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="$compact_axis")
    _ = p2.fig
    f2 = p2.axd["A"].yaxis.get_major_formatter()
    assert f2(500_000.0, 0) == "$0.5M"
    assert f2(2_000_000.0, 0) == "$2M"

    # 3. Explicit unit scaling ("M", "$B:.2f", "$abs_M")
    p3 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="$M:.2f")
    _ = p3.fig
    f3 = p3.axd["A"].yaxis.get_major_formatter()
    assert f3(500_000.0, 0) == "$0.50M"
    assert f3(-1_250_000.0, 0) == "-$1.25M"

    # 4. Scaled percent ".1f%", template "{x:.1f} bps", and 1-arg callable all work identically in yfmt
    p4 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt=".1f%")
    _ = p4.fig
    assert p4.axd["A"].yaxis.get_major_formatter()(12.5, 0) == "12.5%"

    p5 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt="{x:+.1f} bps")
    _ = p5.fig
    assert p5.axd["A"].yaxis.get_major_formatter()(12.5, 0) == "+12.5 bps"

    p6 = pt.Plotter(df).plot(kind="bar", x="x", y="v").set(yfmt=lambda v: f"({abs(v):,.0f})" if v < 0 else f"{v:,.0f}")
    _ = p6.fig
    assert p6.axd["A"].yaxis.get_major_formatter()(-1250.0, 0) == "(1,250)"


def test_set_xticklabels_xrot_persists_after_outward_spines():
    df = pd.DataFrame({"q": ["2021 Q3", "2021 Q4", "2022 Q1"], "v": [10, 20, 30], "r": [11.0, 12.0, 13.0]})
    p = (
        pt.Plotter(df)
        .plot(kind="bar", on="A", x="q", y="v")
        .plot(kind="line", on="A^", x="q", y="r", color="black", linestyle=":")
        .set(on="all", xticks=[0, 1, 2], xticklabels=["2021 Q3", "2021 Q4", "2022 Q1"], xrot=90, xha="right")
    )
    _ = p.fig
    lbls = p.axd["A"].get_xticklabels()
    assert [t.get_rotation() for t in lbls] == [90.0, 90.0, 90.0]
    assert [t.get_ha() for t in lbls] == ["right", "right", "right"]


def test_hide_spines_idempotent_preserves_custom_tick_props():
    df = pd.DataFrame({"q": ["Q1", "Q2"], "v": [10, 20]})
    p = pt.Plotter(df).plot(kind="bar", x="q", y="v")
    _ = p.fig  # First layout positions spines outward
    p.apply(lambda ax: [lbl.set_fontweight("bold") for lbl in ax.get_xticklabels()])
    _ = p.fig  # Second layout must not reset ticks
    assert [lbl.get_fontweight() for lbl in p.axd["A"].get_xticklabels()] == ["bold", "bold"]


def test_xtick_fn_not_applied_twice_on_dual_axis_all():
    df = pd.DataFrame({"q": ["2023-Q1", "2023-Q4"], "v": [10, 20], "r": [1.0, 2.0]})
    p = (
        pt.Plotter(df)
        .plot(kind="bar", on="A", x="q", y="v")
        .plot(kind="line", on="A^", x="q", y="r")
        .set(on="all", xtick_fn=lambda s: f"YR-{s[:4]}")
    )
    _ = p.fig
    assert [lbl.get_text() for lbl in p.axd["A"].get_xticklabels()] == ["YR-2023", "YR-2023"]


def test_plot_line_width_does_not_clobber_hline():
    df = pd.DataFrame({"x": [1, 2], "y": [10, 20]})
    p = (
        pt.Plotter(df)
        .plot(kind="hline", y=15.0, color="grey", linewidth=0.5)
        .plot(kind="line", x="x", y="y", width=3.0)
    )
    _ = p.fig
    lines = p.axd["A"].get_lines()
    assert lines[0].get_linewidth() == 0.5
    assert lines[1].get_linewidth() == 3.0


def test_data_labels_idempotent_and_clearable():
    df = pd.DataFrame({"cat": ["A", "B"], "val": [12.34, 45.67]})
    p = pt.Plotter(df).plot(kind="bar", x="cat", y="val")
    p.set(data_labels=".1f")
    assert [t.get_text() for t in p.axd["A"].texts] == ["12.3", "45.7"]
    p.set(data_labels=".2f")
    assert [t.get_text() for t in p.axd["A"].texts] == ["12.34", "45.67"]
    p.set(data_labels=False)
    assert len(p.axd["A"].texts) == 0


def test_box_palette_with_hspan_patch():
    import matplotlib.colors as mcolors

    df = pd.DataFrame({"g": ["A", "A", "B", "B"], "v": [1.0, 2.0, 3.0, 4.0]})
    p = (
        pt.Plotter(df)
        .plot(kind="hspan", ymin=1.5, ymax=3.5, color="yellow", alpha=0.2)
        .plot(kind="box", x="g", y="v", color={"A": "crimson", "B": "navy"})
    )
    _ = p.fig
    # First patch is hspan (yellow), next two are box patches (crimson, navy)
    assert mcolors.to_hex(p.axd["A"].patches[0].get_facecolor()) == mcolors.to_hex("yellow")
    assert mcolors.to_hex(p.axd["A"].patches[1].get_facecolor()) == mcolors.to_hex("crimson")
    assert mcolors.to_hex(p.axd["A"].patches[2].get_facecolor()) == mcolors.to_hex("navy")


def test_grammar_layer_methods_shared_defaults_and_no_bleed():
    df_bars = pd.DataFrame({"q": ["Q1", "Q2"], "val": [100, 200]})
    df_line = pd.DataFrame({"q": ["Q1", "Q2"], "ratio": [11.0, 12.5]})

    p = (
        pt.Plotter(x="q", figsize=(8, 4), style={"consolidate_legends": "panel"})
        .plot(df_bars, kind="bar", y="val", color="#2a9d8f", title="Bars")
        .plot(df_line, kind="line", y="ratio", on="A^", color="black", linestyle=":")
        .set(on="primary", yfmt="$compact", xrot=0)
        .set(on="secondary", yfmt="%")
    )
    _ = p.fig
    assert p.axd["A"].has_data()
    assert p.axd["A^"].has_data()
    assert p.axd["A"].get_title() == "Bars"
    assert p.axd["A^"].get_title() == ""
    # Passing per-layer df must not clobber p.df (still None)
    assert p.df is None


def test_grammar_multi_channel_scatter_and_line():
    df = pd.DataFrame(
        {
            "x": [1, 2, 3, 4],
            "y": [10, 20, 15, 25],
            "grp": ["A", "A", "B", "B"],
            "shape_col": ["S1", "S2", "S1", "S2"],
            "sz": [100, 200, 300, 400],
        }
    )
    p_scat = pt.Plotter(df, x="x", y="y").plot(kind="scatter", color="grp", shape="shape_col", size="sz")
    _ = p_scat.fig
    _, labels = p_scat.axd["A"].get_legend_handles_labels()
    assert set(labels) == {"A / S1", "A / S2", "B / S1", "B / S2"}
    assert len(p_scat.axd["A"].collections) == 4

    df_line = pd.DataFrame(
        {
            "t": [1, 2, 1, 2, 1, 2, 1, 2],
            "v": [10, 12, 8, 9, 15, 16, 11, 13],
            "bank": ["JPM", "JPM", "JPM", "JPM", "Citi", "Citi", "Citi", "Citi"],
            "scn": ["Base", "Base", "Adv", "Adv", "Base", "Base", "Adv", "Adv"],
        }
    )
    p_line = pt.Plotter(df_line, x="t", y="v").plot(kind="line", color="bank", linetype="scn")
    _ = p_line.fig
    lines = p_line.axd["A"].get_lines()
    assert len(lines) == 4
    styles = {ln.get_linestyle() for ln in lines}
    assert styles == {"-", "--"}


def test_grammar_ribbon_layer():
    df = pd.DataFrame({"t": [1, 2, 3], "lo": [8.0, 9.0, 10.0], "mid": [10.0, 11.0, 12.0], "hi": [12.0, 13.0, 14.0]})
    p = (
        pt.Plotter(df, x="t")
        .plot(kind="ribbon", ymin="lo", ymax="hi", color="steelblue", alpha=0.2, label="Band")
        .plot(kind="line", y="mid", color="black", label="Mean")
    )
    _ = p.fig
    assert len(p.axd["A"].collections) >= 1
    assert len(p.axd["A"].get_lines()) == 1


def test_grammar_2d_facet_grid_deferred_multilayer():
    df = pd.DataFrame(
        {
            "island": ["Biscoe", "Biscoe", "Dream", "Dream"] * 2,
            "sex": ["F", "F", "F", "F", "M", "M", "M", "M"],
            "x": [1, 2, 1, 2, 1, 2, 1, 2],
            "y": [10, 12, 14, 16, 11, 13, 15, 17],
            "lo": [9, 11, 13, 15, 10, 12, 14, 16],
            "hi": [11, 13, 15, 17, 12, 14, 16, 18],
        }
    )
    p = (
        pt.Plotter(df).facet(rows="island", cols="sex", sharex=True, sharey=True)
        .plot(kind="ribbon", x="x", ymin="lo", ymax="hi", color="steelblue", alpha=0.2)
        .plot(kind="line", x="x", y="y", color="black")
        .plot(kind="hline", y=12.0, color="grey", linestyle="--")
    )
    _ = p.fig
    assert set(p.axd.keys()) == {"Biscoe | F", "Biscoe | M", "Dream | F", "Dream | M"}
    for ax in p.axd.values():
        assert len(ax.collections) >= 1
        assert len(ax.get_lines()) == 2  # data line + hline
    # Column titles on top row, row labels on leftmost column
    assert p.axd["Biscoe | F"].get_title() == "F"
    assert p.axd["Biscoe | M"].get_title() == "M"
    assert p.axd["Biscoe | F"].get_ylabel() == "Biscoe"
    assert p.axd["Dream | F"].get_ylabel() == "Dream"


def test_auto_dual_axis_legend_and_set_formatters():
    df = pd.DataFrame({"day": ["Thur", "Fri"], "bill": [18.0, 22.0], "tip": [2.75, 3.5]})
    p = (
        pt.Plotter(df, x="day")
        .plot(kind="bar", y="bill")
        .plot(kind="line", y="tip", on="A^", color="crimson")
        .set(on="A", yfmt="$,.0f", xrot=0)
        .set(on="A^", yfmt="$.2f")
    )
    _ = p.fig
    assert p.axd["A"].yaxis.get_major_formatter()(18.0, 0) == "$18"
    assert p.axd["A^"].yaxis.get_major_formatter()(2.75, 0) == "$2.75"
    # Auto-merged panel legend puts both series on A and removes A^ legend
    assert p.axd["A"].get_legend() is not None
    leg_labels = [t.get_text() for t in p.axd["A"].get_legend().get_texts()]
    assert "bill" in leg_labels and "tip" in leg_labels
    assert p.axd["A^"].get_legend() is None

    # Explicit consolidate_legends=False keeps separate legends
    p_sep = (
        pt.Plotter(df, x="day", style={"consolidate_legends": False})
        .plot(kind="bar", y="bill")
        .plot(kind="line", y="tip", on="A^", color="crimson")
    )
    _ = p_sep.fig
    assert p_sep.axd["A"].get_legend() is not None
    assert p_sep.axd["A^"].get_legend() is not None


def test_facet_multi_dataframe_fanout_order_and_titles():
    df_bars = pd.DataFrame(
        {
            "bank": ["TD", "TD", "RY", "RY", "BMO", "BMO"],
            "date": ["Q1", "Q2", "Q1", "Q2", "Q1", "Q2"],
            "val": [100, 120, 200, 210, 80, 90],
        }
    )
    df_line = pd.DataFrame(
        {
            "bank": ["TD", "TD", "RY", "RY", "BMO", "BMO"],
            "date": ["Q1", "Q2", "Q1", "Q2", "Q1", "Q2"],
            "ratio": [12.0, 12.5, 13.0, 13.2, 11.5, 11.8],
        }
    )
    p = (
        pt.Plotter(df_bars, x="date")
        .facet(
            by="bank",
            ncols=2,
            order=["RY", "TD", "BMO"],
            titles={"RY": "Royal Bank", "TD": "TD Bank", "BMO": "BMO"},
        )
        .plot(kind="bar", y="val")
        .plot(df_line, kind="line", y="ratio", secondary_y=True, color="black", linestyle=":")
        .set(on="primary", yfmt="compact")
        .set(on="secondary", yfmt="%")
    )
    _ = p.fig
    primary_keys = [k for k in p.axd if "^" not in k]
    assert primary_keys == ["RY", "TD", "BMO"]
    assert p.axd["RY"].get_title() == "Royal Bank"
    assert p.axd["TD"].get_title() == "TD Bank"
    assert {"RY^", "TD^", "BMO^"}.issubset(p.axd.keys())
    for k in primary_keys:
        assert p.axd[k].has_data()
        assert p.axd[f"{k}^"].has_data()


def test_facet_after_plot_raises_value_error():
    df = pd.DataFrame({"g": ["a", "b"], "x": [1, 2], "y": [3, 4]})
    p = pt.Plotter(df).plot(kind="line", x="x", y="y")
    with pytest.raises(ValueError, match="must be called before .plot"):
        p.facet(by="g")
