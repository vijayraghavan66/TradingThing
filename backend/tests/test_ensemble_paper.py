from contextlib import closing

from app.intel.ensemble_paper import MODEL, publish
from app.intel.learning import connect
from app.intel.model_paper import ModelPaper
from app.intel.paper_market import NSE


def test_consensus_is_origin_matched_conservative_and_append_only(tmp_path):
    target_home = tmp_path/'target'
    with closing(connect(tmp_path/'source')) as source, closing(connect(target_home)) as target:
        schema = '''create table paper_publications(id integer primary key,model,version,symbol,feature_ts,
                 published,expires,anchor,expected,unique(version,symbol,feature_ts))'''
        source.execute(schema)
        target.execute(schema)
        with source:
            source.executemany('insert into paper_publications values(null,?,?,?,?,?,?,?,?)', [
                ('lightgbm','l1','MATCH.NS',700,1000,1900,100,.02),
                ('catboost','c1','MATCH.NS',700,1001,1900,100,-.01),
                ('lightgbm','l1','STALE.NS',700,920,1900,100,.02),
                ('catboost','c1','STALE.NS',700,1001,1900,100,.02),
                ('catboost','c1','MATCH.NS',695,1001,1900,100,.09),
            ])
        publish(source,target,1002)
        publish(source,target,1003)
        assert target.execute('select model,symbol,published,expected from paper_publications').fetchall() == [
            (MODEL,'MATCH.NS',1001,-.01)]
        with source:
            source.execute('insert into predictions values(?,?,?,?,?,?,?,?,?)',('l1','nse','MATCH.NS',700,1600,.02,'BUY','fixture',.005))
        publish(source,target,1901)
        assert target.execute('select actual from predictions').fetchone() == (.005,)
        book = ModelPaper(target_home/'paper.db',target_home/'learning.db',NSE,models=(MODEL,))
        assert [row['model'] for row in book.report({},1901)['books']] == [MODEL]
